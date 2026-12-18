"""管线编排（桌面端与后台服务共用）。

流程：
  循环检测 -> 开播? -> 拉流(PyAV) -> 转写(FunASR) + 录制(MP3)
                ^                        |
                +---- 断流/下播 自动重连 --+

稳定性设计（参考 StreamCap）：
- 未开播按 poll_interval 轮询；两次检测之间至少间隔 15s，避免高频请求触发风控；
- 检测失败指数退避（15s/30s/60s）；
- 抖音拉流地址有效期仅数分钟：解码端超时或断流后，立即重新获取全新地址并开启新分片；
- 停止信号通过 threading.Event 传递，保证线程可及时退出。
"""
from __future__ import annotations

import os
import queue
import threading
import time
import urllib.parse
from datetime import datetime
from typing import List, Optional

from .capture import AudioCapture, CaptureBroken
from .config import DEFAULT_CONFIG
from .recorder import MP3Recorder
from .stream.fetcher import DouyinFetcher, DouyinFetchError, StreamInfo, UnsupportedUrlError
from .transcriber import Transcriber
from .utils import sanitize_filename, setup_logger

logger = setup_logger()

MIN_DETECT_INTERVAL = 15     # 两次检测最小间隔（防风控）
MAX_BACKOFF = 60             # 检测失败最大退避
SILENT_CHUNKS_TO_CUT = 2     # 连续 N 个推理块无输出（约 N*600ms 静音）则切句
CHUNK_DURATION = 0.6         # 每个 PCM 块对应的音频时长（秒）
AUTOSAVE_INTERVAL = 60       # 字幕自动保存间隔（秒，写死）
PAUSE_LINE_PREFIX = "（停顿"  # 停顿标记前缀（全角括号，与 [HH:MM:SS] 时间戳区分）


class Monitor:
    def __init__(self, config: dict, emit):
        self.cfg = {**DEFAULT_CONFIG, **config}
        self.emit = emit
        self._stop = threading.Event()
        self._loader = None
        self.fetcher: Optional[DouyinFetcher] = None
        self.transcriber: Optional[Transcriber] = None
        # 本次运行实际写入的录音文件（供界面在结束时提示保存位置）
        self.session_files: List[str] = []
        # 拼接句缓冲
        self._sentence_buf = ""
        self._silent_count = 0
        # 停顿检测
        self._pause_detection = bool(self.cfg.get("pause_detection", True))
        self._pause_threshold = max(1.0, float(self.cfg.get("pause_threshold", 2.0)))
        self._pause_inserted = False       # 当前是否有"正在持续增长"的停顿行
        self._pause_silent_count = 0       # 连续静音块数（× 块长 = 停顿音频时长，不随切句重置）
        self._last_text_time: Optional[float] = None  # 是否出现过语音（None 表示全程静音）
        # 时间线开关
        self._show_ts = bool(self.cfg.get("show_timestamp", True))
        # 积压水位（待处理音频块数估算）
        self._capture_start: Optional[float] = None
        self._processed_seconds = 0.0
        self._last_backlog_emit = 0.0

    # ------------------------------------------------------------------ #
    def request_stop(self) -> None:
        """请求停止（非阻塞）。"""
        self._stop.set()

    def run(self) -> None:
        """同步执行直到收到停止信号或发生致命错误。"""
        try:
            self._run()
        except Exception as exc:  # 兜底，避免线程静默崩溃
            logger.exception("pipeline crashed")
            self.emit("error", f"管线异常退出: {exc}")
        finally:
            self.emit("recording", False, "")
            self.emit("live", False, "")
            self.emit("checking", "已停止")

    # ------------------------------------------------------------------ #
    # 主循环
    # ------------------------------------------------------------------ #
    def _load_model(self):
        cfg = self.cfg
        model = Transcriber(
            device=cfg.get("model_device", "cpu"),
            chunk_ms=int(cfg.get("asr_chunk_ms", 600)),
            use_punct=bool(cfg.get("use_punct", True)),
        )
        model.load(progress_cb=lambda msg: self.emit("checking", msg))
        self.transcriber = model
        extra = "，标点恢复已启用" if self.transcriber.has_punc else ""
        self.emit("log", "INFO", f"流式转写模型加载完成{extra}")

    def _prepare_asr(self):
        try:
            self._load_model()
        except Exception as exc:
            self.emit("log", "ERROR", f"模型不可用，继续仅录音，重启服务可重试: {exc}")

    def _consume_audio(self, chunks, finished, session_base, lines):
        # 下载模型没有确定时限，断流后不能让下载阻塞下一次拉流。
        while self._loader.is_alive():
            self._loader.join(timeout=1)
            if finished.is_set() and self._loader.is_alive():
                self.emit("log", "WARN", "分片结束时模型仍在加载，本分片只保留录音")
                return
        while True:
            item = chunks.get()
            if item is None:
                return
            if self.transcriber is not None:
                pcm, timestamp = item
                self._recognize(pcm, timestamp, session_base, lines)

    def _recognize(self, pcm, timestamp, session_base, lines):
        self._audio_time = timestamp
        try:
            text = self.transcriber.feed(pcm)
        except Exception as exc:
            self.emit("log", "ERROR", f"转写失败: {exc}")
            return
        self._on_text(text, lines)
        if time.monotonic() - self._last_autosave >= AUTOSAVE_INTERVAL:
            self._last_autosave = time.monotonic()
            self._save_transcript(session_base, lines)
            self.emit("autosave", datetime.now().strftime("%H:%M:%S"))

    def _run(self) -> None:
        cfg = self.cfg
        url = (cfg.get("live_url") or "").strip()
        if not url:
            self.emit("error", "直播间链接为空")
            return
        save_dir = cfg.get("save_dir") or os.path.join(os.path.expanduser("~"), "DouyinLiveASR")
        try:
            os.makedirs(save_dir, exist_ok=True)
        except OSError as exc:
            self.emit("error", f"无法创建保存目录: {exc}")
            return

        self.fetcher = DouyinFetcher(cookies=cfg.get("cookies") or "", proxy=None, timeout=15)
        if cfg.get("asr", True):
            if cfg.get("background_asr"):
                # 后台服务优先录音，模型下载和推理均不阻塞拉流。
                self._loader = threading.Thread(target=self._prepare_asr, daemon=True)
                self._loader.start()
            else:
                try:
                    self._load_model()
                except Exception as exc:
                    self.emit("error", str(exc))
                    self.fetcher.close()
                    return

        poll_interval = max(MIN_DETECT_INTERVAL, int(cfg.get("poll_interval", 60)))
        anchor_name = ""
        session_base: Optional[str] = None
        segment = 0
        transcript_lines: List[str] = []
        failures = 0
        last_fetch_time = -MIN_DETECT_INTERVAL

        try:
            while not self._stop.is_set():
                # 限频：保证相邻两次检测间隔
                elapsed = time.monotonic() - last_fetch_time
                if elapsed < MIN_DETECT_INTERVAL:
                    self._stop.wait(MIN_DETECT_INTERVAL - elapsed)
                    continue
                last_fetch_time = time.monotonic()

                self.emit("checking", "正在检测直播状态...")
                try:
                    info = self.fetcher.fetch(url)
                    failures = 0
                except DouyinFetchError as exc:
                    failures += 1
                    wait = min(MAX_BACKOFF, MIN_DETECT_INTERVAL * 2 ** min(failures - 1, 2))
                    self.emit("log", "WARN", f"检测失败（{exc}），{wait}s 后重试")
                    self.emit("checking", f"检测失败，{wait}s 后重试")
                    self._stop.wait(wait)
                    continue
                except UnsupportedUrlError as exc:
                    self.emit("error", str(exc))
                    break

                if info and info.is_live and (info.flv_url or info.m3u8_url or info.audio_url):
                    anchor_name = info.anchor_name or anchor_name or "主播"
                    self.emit("live", True, anchor_name)
                    title = f" | {info.title}" if info.title else ""
                    self.emit("log", "INFO", f"已开播: {anchor_name}{title}")
                    if session_base is None:
                        session_base = self._new_session_base(save_dir, anchor_name)
                        transcript_lines = []
                        segment = 0
                        self._last_text_time = None
                        self._pause_silent_count = 0
                        self._pause_inserted = False
                    self._capture_session(info, session_base, segment, transcript_lines)
                    segment += 1
                    # 循环回到顶部：若仍在直播则重新取地址开启新分片
                else:
                    name = info.anchor_name if info else (anchor_name or "")
                    self.emit("live", False, name)
                    if session_base is not None:
                        self._save_transcript(session_base, transcript_lines)
                        self.emit("log", "INFO", "直播结束，继续监控")
                        session_base = None
                    self.emit("checking", f"未开播，{poll_interval}s 后重试")
                    self.emit("log", "INFO", f"未开播（{name or '未知'}），{poll_interval}s 后重试")
                    self._stop.wait(poll_interval)
        finally:
            if session_base is not None:
                self._save_transcript(session_base, transcript_lines)
            self.fetcher.close()
            self.emit("checking", "已停止")

    # ------------------------------------------------------------------ #
    # 单次拉流会话
    # ------------------------------------------------------------------ #
    def _capture_session(
        self,
        info: StreamInfo,
        session_base: str,
        segment: int,
        transcript_lines: List[str],
    ) -> None:
        """拉取一次流并转写/录制，直到断流或停止。"""
        seg_no = segment + 1

        # 是否保存 MP3（仅转写模式不创建录制器）
        record_mp3 = bool(self.cfg.get("record_mp3", True))
        recorder: Optional[MP3Recorder] = None
        capture: Optional[AudioCapture] = None
        stream_url: Optional[str] = None
        # 依次尝试候选源（默认 FLV -> HLS），一个不可用立即换下一个
        for candidate in self._candidate_urls(info):
            c = AudioCapture(candidate)
            try:
                c.open()
                capture = c
                stream_url = candidate
                break
            except Exception as exc:
                c.close()
                self.emit("log", "WARN", f"拉流地址不可用: {type(exc).__name__}")
        if capture is None or stream_url is None:
            self.emit("log", "ERROR", "所有拉流地址均不可用，稍后自动重试")
            self.emit("recording", False, "")
            return

        if record_mp3:
            try:
                recorder = MP3Recorder(f"{session_base}_seg{seg_no:03d}.mp3")
            except Exception as exc:
                self.emit("log", "ERROR", f"创建录音文件失败: {exc}")
                capture.close()
                self.emit("recording", False, "")
                return
            if not self.cfg.get("background_asr"):
                self.session_files.append(recorder.path)
            self.emit("recording", True, recorder.path)

        self.emit(
            "log", "INFO",
            f"开始拉流（分片 {seg_no}）（MP3 录制{'开' if record_mp3 else '关'}）",
        )

        # 重置积压水位统计
        self._capture_start = time.time()
        self._processed_seconds = 0.0
        self._last_backlog_emit = 0.0
        self._last_autosave = time.monotonic()
        self._audio_time = datetime.now()
        worker = None
        if self._loader is not None:
            chunks = queue.Queue(maxsize=500)  # 最多缓冲 5 分钟，约 9.6 MB
            finished = threading.Event()
            worker = threading.Thread(
                target=self._consume_audio, args=(chunks, finished, session_base, transcript_lines)
            )
            worker.start()
        skipped = 0
        try:
            while not self._stop.is_set():
                try:
                    pcm = capture.read_chunk()
                except CaptureBroken as exc:
                    self.emit("log", "WARN", f"拉流中断: {exc}")
                    break
                if pcm is None:
                    self.emit("log", "INFO", "流已结束（下播或地址过期）")
                    break

                timestamp = datetime.now()
                if recorder is not None:
                    try:
                        recorder.write(pcm)
                    except Exception as exc:
                        self.emit("log", "ERROR", f"写入录音失败: {exc}")
                        break
                if worker is not None:
                    try:
                        chunks.put_nowait((pcm, timestamp))
                    except queue.Full:
                        skipped += 1
                        if skipped == 1:
                            self.emit("log", "WARN", "转写积压超过 5 分钟，跳过部分转写，录音继续")
                elif self.transcriber:
                    self._recognize(pcm, timestamp, session_base, transcript_lines)

                # 积压水位：已处理音频时长落后真实时间的部分 = 待处理块数
                self._processed_seconds += CHUNK_DURATION
                if time.time() - self._last_backlog_emit >= 1.0:
                    self._last_backlog_emit = time.time()
                    self.emit("backlog", self._calc_backlog())

        finally:
            if recorder is not None:
                try:
                    recorder.close()
                except Exception as exc:
                    self.emit("log", "ERROR", f"关闭录音文件失败: {exc}")
            if capture is not None:
                capture.close()
            if worker:
                finished.set()
                while worker.is_alive():
                    try:
                        chunks.put(None, timeout=1)
                        break
                    except queue.Full:
                        continue
                worker.join()
                if skipped:
                    self.emit("log", "WARN", f"本分片跳过 {skipped} 个转写块")
            self._flush_transcript(transcript_lines)
            self._save_transcript(session_base, transcript_lines)
            self._capture_start = None
            self.emit("backlog", -1)
            self.emit("recording", False, "")

    def _calc_backlog(self) -> int:
        """估算当前待处理音频块数（0 表示处理跟得上实时）。"""
        if self._capture_start is None:
            return -1
        wall_seconds = time.time() - self._capture_start
        backlog_seconds = wall_seconds - self._processed_seconds
        return max(0, int(round(backlog_seconds / CHUNK_DURATION)))

    # ------------------------------------------------------------------ #
    # 工具方法
    # ------------------------------------------------------------------ #
    def _candidate_urls(self, info: StreamInfo) -> List[str]:
        """按优先级返回候选拉流地址列表（依次尝试）。"""
        urls: List[str] = []
        if self.cfg.get("prefer_hls"):
            if info.m3u8_url:
                urls.append(info.m3u8_url)
            if info.flv_url:
                urls.append(info.flv_url)
        else:
            # 默认 FLV（延迟更低）；FLV 为 h265 编码时不可用，改走 HLS
            if info.flv_url:
                codec = urllib.parse.parse_qs(urllib.parse.urlparse(info.flv_url).query).get("codec", [""])[0]
                if codec != "h265":
                    urls.append(info.flv_url)
            if info.m3u8_url:
                urls.append(info.m3u8_url)
            if info.flv_url and info.flv_url not in urls:
                urls.append(info.flv_url)  # h265 场景的兜底
        if not urls and info.audio_url:
            urls.append(info.audio_url)
        return urls

    # ------------------------------------------------------------------ #
    # 文本处理：流式输出 + 静音切句拼接
    # ------------------------------------------------------------------ #
    def _on_text(self, text: Optional[str], transcript_lines: List[str]) -> None:
        """处理一个推理块的输出：输出到流式区；静音时切句并输出到拼接区。"""
        if text:
            self._sentence_buf += text
            self._silent_count = 0
            self._pause_silent_count = 0
            self._pause_inserted = False
            self._last_text_time = time.time()
            if self._show_ts:
                self.emit("transcript", f"[{self._audio_time.strftime('%H:%M:%S')}] {text}")
            else:
                self.emit("transcript", text)
        else:
            self._silent_count += 1
            self._pause_silent_count += 1
            if self._silent_count >= SILENT_CHUNKS_TO_CUT:
                self._finalize_sentence(transcript_lines)
            # 停顿检测：以"静音块数 × 块长"折算音频时长（不受推理耗时影响）。
            # 首次越过阈值插入 （停顿X秒），之后每个静音块就地更新时长，语音恢复时定格为最终值。
            if self._pause_detection and self._last_text_time is not None:
                gap = self._pause_silent_count * CHUNK_DURATION
                if gap >= self._pause_threshold:
                    line = f"{PAUSE_LINE_PREFIX}{gap:.1f}秒）"
                    if self._pause_inserted and transcript_lines and transcript_lines[-1].startswith(PAUSE_LINE_PREFIX):
                        # 已有停顿行：就地更新时长
                        transcript_lines[-1] = line
                        self.emit("pause_update", line)
                    else:
                        # 首次越过阈值：插入新停顿行
                        self._pause_inserted = True
                        transcript_lines.append(line)
                        self.emit("sentence", line)

    def _finalize_sentence(self, transcript_lines: List[str]) -> None:
        """把缓冲文本合成一句（可选补标点），输出到拼接区并写入字幕文件。"""
        buf = self._sentence_buf.strip()
        self._sentence_buf = ""
        self._silent_count = 0
        if not buf:
            return
        if self.transcriber is not None and self.transcriber.has_punc:
            try:
                buf = self.transcriber.restore_punct(buf)
            except Exception as exc:
                logger.warning("punct restore failed: %s", exc)
        if self._show_ts:
            line = f"[{self._audio_time.strftime('%H:%M:%S')}] {buf}"
        else:
            line = buf
        transcript_lines.append(line)
        self.emit("sentence", line)

    def _flush_transcript(self, transcript_lines: List[str]) -> None:
        """会话结束：冲刷 ASR 缓存尾部文本并切出最后一句话。"""
        if self.transcriber is None:
            self._finalize_sentence(transcript_lines)
            return
        try:
            tail = self.transcriber.flush()
        except Exception as exc:
            logger.warning("ASR flush failed: %s", exc)
            tail = None
        if tail:
            self._sentence_buf += tail
        self._finalize_sentence(transcript_lines)

    @staticmethod
    def _new_session_base(save_dir: str, anchor_name: str) -> str:
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        return os.path.join(save_dir, f"{sanitize_filename(anchor_name)}_{ts}")

    def _save_transcript(self, session_base: str, lines: List[str]) -> None:
        if self.transcriber is None:
            return
        path = session_base + "_transcript.txt"
        try:
            with open(path + ".tmp", "w", encoding="utf-8") as f:
                f.write("\n".join(lines))
            os.replace(path + ".tmp", path)
        except OSError as exc:
            logger.error("save transcript failed: %s", exc)
