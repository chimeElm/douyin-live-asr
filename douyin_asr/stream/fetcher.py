"""抖音流地址获取（纯 Python，httpx 实现）。

支持三类链接：
- live.douyin.com/{房间号或抖音号}          -> 网页 web/enter API
- v.douyin.com/短链 / douyin.com/user/主页  -> App reflow/info API（自动跟随重定向解析 sec_user_id）

风控处理：
- 每次请求使用 a_bogus 动态签名（见 ab_sign.py），签名绑定请求参数与 UA；
- 请求带浏览器 UA / referer / ttwid Cookie；
- 响应为空或非 JSON 视为触发风控/验证码，抛出 DouyinFetchError；
- 调用方可配置自己的抖音 Cookie 降低风控概率。

注意：拉流地址（flv/m3u8）带签名且有效期仅数分钟，断流后必须重新 fetch 获取新地址。
"""
from __future__ import annotations

import json
import re
import urllib.parse
from dataclasses import dataclass
from typing import Optional

import httpx

from .ab_sign import ab_sign

_PC_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/123.0.0.0 Safari/537.36"
)
_MOBILE_UA = (
    "Mozilla/5.0 (Linux; Android 11; SAMSUNG SM-G973U) AppleWebKit/537.36 "
    "(KHTML, like Gecko) SamsungBrowser/14.2 Chrome/87.0.4280.141 Mobile Safari/537.36"
)

_PC_HEADERS = {
    "user-agent": _PC_UA,
    "accept-language": "zh-CN,zh;q=0.8,zh-TW;q=0.7,zh-HK;q=0.5,en-US;q=0.3,en;q=0.2",
    "referer": "https://live.douyin.com/",
}
_MOBILE_HEADERS = {
    "user-agent": _MOBILE_UA,
    "accept-language": "zh-CN,zh;q=0.8,zh-TW;q=0.7,zh-HK;q=0.5,en-US;q=0.3,en;q=0.2",
}

# 只录音频：清晰度越高码率越大、浪费带宽，固定取最低档即可。
# 抖音返回的拉流地址列表按"原画→最低"排列，索引 4 为最低档。
LOWEST_QUALITY_INDEX = 4


class DouyinFetchError(Exception):
    """抖音流信息获取失败（含触发风控）。"""


class UnsupportedUrlError(Exception):
    """无法识别的直播间链接。"""


@dataclass
class StreamInfo:
    """归一化后的直播间信息。"""

    is_live: bool = False
    anchor_name: Optional[str] = None
    title: Optional[str] = None
    live_url: Optional[str] = None
    flv_url: Optional[str] = None
    m3u8_url: Optional[str] = None
    status: int = 4  # 2=直播中, 4=未开播
    audio_url: Optional[str] = None


class DouyinFetcher:
    """抖音直播间流地址获取器（线程内同步使用）。"""

    def __init__(self, cookies: str = "", proxy: Optional[str] = None, timeout: float = 15.0):
        self.cookies = cookies.strip()
        self.proxy = proxy or None
        self.timeout = timeout
        self._client: Optional[httpx.Client] = None

    # ------------------------------------------------------------------ #
    # 对外入口
    # ------------------------------------------------------------------ #
    def fetch(self, url: str) -> StreamInfo:
        """根据直播间链接获取流信息。"""
        url = url.strip()
        if "live.douyin.com/" in url:
            web_rid = url.split("?")[0].rstrip("/").rsplit("/", 1)[-1]
            if not web_rid:
                raise DouyinFetchError(f"无法从链接中解析直播间 ID: {url}")
            try:
                room = self._fetch_web_room(web_rid)
                return self._parse_room(room, url)
            except DouyinFetchError:
                self.close()
                raise
            except (AttributeError, TypeError, ValueError, KeyError) as exc:
                self.close()
                raise DouyinFetchError("直播间响应格式异常") from exc
        elif "v.douyin.com/" in url or "www.douyin.com/user" in url or "douyin.com/user" in url:
            room = self._fetch_app_room(url)
        else:
            raise UnsupportedUrlError(f"不支持该链接格式: {url}")

        return self._parse_room(room, url)

    def close(self) -> None:
        if self._client is not None:
            self._client.close()
            self._client = None

    # ------------------------------------------------------------------ #
    # 网络请求
    # ------------------------------------------------------------------ #
    @property
    def client(self) -> httpx.Client:
        if self._client is None:
            self._client = httpx.Client(
                proxy=self.proxy,
                timeout=self.timeout,
                follow_redirects=True,
            )
        return self._client

    def _get_json(self, url: str, headers: dict) -> dict:
        try:
            if self.cookies:
                headers = {**headers, "cookie": self.cookies}
            resp = self.client.get(url, headers=headers)
            if resp.is_error:
                raise DouyinFetchError(f"接口返回 HTTP {resp.status_code}")
        except httpx.HTTPError as exc:
            raise DouyinFetchError(f"网络请求失败: {exc}") from exc
        if not resp.text or not resp.text.strip():
            raise DouyinFetchError("请求返回为空，可能触发风控")
        try:
            result = resp.json()
            if not isinstance(result, dict) or not isinstance(result.get("data"), dict):
                raise DouyinFetchError("接口未返回有效的直播间数据")
            return result
        except json.JSONDecodeError as exc:
            raise DouyinFetchError(f"响应不是有效 JSON（可能触发风控/验证码）: {resp.text[:120]}") from exc

    def _head_ok(self, url: str) -> bool:
        """探测流地址是否可访问（m3u8 探测，失败时降档用）。"""
        try:
            resp = self.client.head(url, headers=_PC_HEADERS, timeout=5)
            return 200 <= resp.status_code < 400
        except httpx.HTTPError:
            return False

    # ------------------------------------------------------------------ #
    # 网页端 API（live.douyin.com/{web_rid}）
    # ------------------------------------------------------------------ #
    def _fetch_web_room(self, web_rid: str) -> dict:
        params = {
            "aid": "6383",
            "app_name": "douyin_web",
            "live_id": "1",
            "device_platform": "web",
            "language": "zh-CN",
            "browser_language": "zh-CN",
            "browser_platform": "Win32",
            "browser_name": "Chrome",
            "browser_version": "116.0.0.0",
            "web_rid": str(web_rid),
            "is_need_double_stream": "false",
            "msToken": "",
        }
        api = "https://live.douyin.com/webcast/room/web/enter/?" + urllib.parse.urlencode(params)
        a_bogus = ab_sign(urllib.parse.urlparse(api).query, _PC_UA)
        api += "&a_bogus=" + a_bogus

        # 复用本站正常下发的匿名会话。失败后由上层退避再试，不连续请求。
        try:
            if not self.cookies and "ttwid" not in self.client.cookies:
                page = self.client.get(f"https://live.douyin.com/{web_rid}", headers=_PC_HEADERS)
                page.raise_for_status()
            json_data = self._get_json(api, _PC_HEADERS)
        except httpx.HTTPError as exc:
            raise DouyinFetchError(f"获取直播状态失败: {exc}") from exc

        data = json_data.get("data") or {}
        room_list = data.get("data") or []
        if not room_list:
            prompts = data.get("prompts")
            if prompts:
                raise DouyinFetchError(f"抖音提示: {prompts}")
            raise DouyinFetchError("未获取到直播间数据（可能未开播或房间不存在）")
        if not isinstance(room_list, list) or not isinstance(room_list[0], dict):
            raise DouyinFetchError("直播间数据格式异常")
        room = room_list[0]
        if str(room.get("status")) not in ("2", "4"):
            raise DouyinFetchError("未知直播状态")
        room["anchor_name"] = (data.get("user") or {}).get("nickname")
        room["live_url"] = f"https://live.douyin.com/{web_rid}"
        return room

    # ------------------------------------------------------------------ #
    # App 端 API（v.douyin.com 短链 / 用户主页）
    # ------------------------------------------------------------------ #
    def _fetch_app_room(self, url: str) -> dict:
        try:
            room_id, sec_uid = self._get_sec_user_id(url)
        except UnsupportedUrlError:
            unique_id = self._get_unique_id(url)
            return self._fetch_web_room(unique_id)

        params = {
            "type_id": "0",
            "live_id": "1",
            "room_id": room_id,
            "sec_user_id": sec_uid,
            "version_code": "99.99.99",
            "app_id": "1128",
            "is_need_double_stream": True,
        }
        api = "https://webcast.amemv.com/webcast/room/reflow/info/?" + urllib.parse.urlencode(params)
        a_bogus = ab_sign(urllib.parse.urlparse(api).query, _MOBILE_UA)
        api += "&a_bogus=" + a_bogus

        json_data = self._get_json(api, _MOBILE_HEADERS)

        data = json_data.get("data") or {}
        room = data.get("room")
        if not room:
            raise DouyinFetchError("App 接口未返回直播间数据（可能未开播或房间不存在）")
        owner = room.get("owner") or {}
        room["anchor_name"] = owner.get("nickname")
        web_rid = owner.get("web_rid")
        room["live_url"] = f"https://live.douyin.com/{web_rid}" if web_rid else url
        return room

    def _get_sec_user_id(self, url: str) -> tuple[str, str]:
        """跟随重定向，从 reflow 链接中解析 room_id 与 sec_user_id。"""
        try:
            resp = self.client.get(url, headers=_PC_HEADERS)
        except httpx.HTTPError as exc:
            raise DouyinFetchError(f"链接跳转失败: {exc}") from exc
        final_url = str(resp.url)
        if "reflow/" in final_url:
            match = re.search(r"sec_user_id=([\w_-]+)&", final_url)
            if not match:
                raise UnsupportedUrlError(f"未找到 sec_user_id: {final_url}")
            room_id = final_url.split("?")[0].rstrip("/").rsplit("/", 1)[-1]
            return room_id, match.group(1)
        raise UnsupportedUrlError(f"链接未跳转到直播间: {final_url}")

    def _get_unique_id(self, url: str) -> str:
        """用户主页兜底：通过分享页解析抖音号（unique_id），再走网页 API。"""
        try:
            resp = self.client.get(url, headers=_PC_HEADERS)
        except httpx.HTTPError as exc:
            raise DouyinFetchError(f"链接跳转失败: {exc}") from exc
        sec_user_id = str(resp.url).split("?")[0].rstrip("/").rsplit("/", 1)[-1]

        try:
            profile = self.client.get(f"https://www.iesdouyin.com/share/user/{sec_user_id}", headers=_PC_HEADERS)
        except httpx.HTTPError as exc:
            raise DouyinFetchError(f"主页解析失败: {exc}") from exc
        matches = re.findall(r'unique_id":"(.*?)","verification_type', profile.text)
        if not matches:
            raise DouyinFetchError("无法从主播主页解析抖音号")
        return matches[-1]

    # ------------------------------------------------------------------ #
    # 归一化：抽取流地址（只录音频，固定最低清晰度优先）
    # ------------------------------------------------------------------ #
    def _parse_room(self, room: dict, url: str) -> StreamInfo:
        info = StreamInfo(
            live_url=room.get("live_url") or url,
            anchor_name=room.get("anchor_name"),
            title=room.get("title"),
            status=int(room.get("status", 4)),
        )
        if info.status != 2:
            return info

        stream_url = room.get("stream_url") or {}
        flv_map: dict = dict(stream_url.get("flv_pull_url") or {})
        hls_map: dict = dict(stream_url.get("hls_pull_url_map") or {})

        # 部分直播间提供独立音轨，服务器优先使用，避免下载视频。
        try:
            raw = stream_url["live_core_sdk_data"]["pull_data"]["stream_data"]
            audio = json.loads(raw)["data"]["ao"]["main"]["flv"]
            if isinstance(audio, str) and audio.startswith(("https://", "http://")):
                info.audio_url = audio
        except (ValueError, TypeError, KeyError):
            pass

        # 合并 ORIGIN 原画档
        origin = self._parse_origin(room)
        if origin:
            flv_map = {**{"ORIGIN": origin["flv"]}, **flv_map}
            hls_map = {**{"ORIGIN": origin["hls"]}, **hls_map}

        flv_map = {k: v for k, v in flv_map.items() if v}
        hls_map = {k: v for k, v in hls_map.items() if v}
        if not flv_map and not hls_map and not info.audio_url:
            raise DouyinFetchError("直播间未返回可用的拉流地址")

        flv_list = self._pad_list(list(flv_map.values()), 5)
        hls_list = self._pad_list(list(hls_map.values()), 5)

        info.is_live = True
        # 只录音频，画质无关紧要：从最低档（索引 4）开始探测，不可用则逐级往上升。
        # 探测对象为 HLS 地址（对网络要求更高，可用则 FLV 同档通常也可用）。
        picked_index: Optional[int] = None
        for i in range(min(len(hls_map), 5) - 1, -1, -1):
            if hls_list[i] and self._head_ok(hls_list[i]):
                picked_index = i
                break
        if picked_index is None:
            picked_index = LOWEST_QUALITY_INDEX  # 全部不可用，兜底取最低档
        info.m3u8_url = hls_list[picked_index] or None
        info.flv_url = flv_list[picked_index] or None
        return info

    @staticmethod
    def _parse_origin(room: dict) -> Optional[dict]:
        """从 live_core_sdk_data 中解析 ORIGIN 原画地址。"""
        try:
            stream_url = room.get("stream_url") or {}
            sdk = stream_url.get("live_core_sdk_data") or {}
            stream_data = (sdk.get("pull_data") or {}).get("stream_data") or ""
            if not stream_data.startswith("{"):
                return None
            main = (json.loads(stream_data).get("data") or {}).get("origin") or {}
            main = main.get("main") or {}
            params = main.get("sdk_params") or "{}"
            if isinstance(params, str):
                params = json.loads(params)
            codec = params.get("VCodec") or ""
            suffix = f"&codec={codec}" if codec else ""
            flv = main.get("flv")
            hls = main.get("hls")
            if not flv and not hls:
                return None
            return {"flv": (flv + suffix) if flv else "", "hls": (hls + suffix) if hls else ""}
        except (json.JSONDecodeError, TypeError, KeyError):
            return None

    @staticmethod
    def _pad_list(items: list, size: int) -> list:
        if not items:
            return [""] * size
        padded = list(items)
        while len(padded) < size:
            padded.append(padded[-1])
        return padded
