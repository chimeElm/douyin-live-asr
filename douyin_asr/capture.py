"""音频拉流解码模块。

使用 PyAV（内嵌 FFmpeg 库）直接打开抖音 FLV/HLS 拉流地址，
解码音频并重采样为 16kHz 单声道 s16 小端 PCM，供 ASR 与 MP3 录制使用。

稳定性：
- 打开流时设置 rw_timeout（15s 无数据判定超时）、自动重连等 avformat 选项；
- 调用方通过 read_chunk() 循环消费，流结束返回 None；
- 解码/网络异常抛 CaptureBroken，由上层触发"重新获取新地址"。
"""
from __future__ import annotations

from typing import Optional

import av
import numpy as np


class CaptureBroken(Exception):
    """拉流中断（断流/URL 过期/解码失败等），上层应重新获取地址。"""


# 传递给 libavformat 的选项：超时、自动重连、容错
_AV_OPTIONS = {
    "rw_timeout": "15000000",      # 15s 无数据视为超时
    "analyzeduration": "3000000",
    "probesize": "2000000",
    "reconnect_streamed": "1",     # 流式重连
    "reconnect_at_eof": "1",       # EOF 后重连
    "reconnect_delay_max": "10",
    "fflags": "discardcorrupt+igndts",
}

# 16kHz 单声道 s16 PCM 的 0.6s 块大小（与 ASR 推理块 600ms 对齐）
DEFAULT_SAMPLE_RATE = 16000
DEFAULT_CHUNK_BYTES = DEFAULT_SAMPLE_RATE * 2 * 6 // 10  # 16000*2*0.6 = 19200


class AudioCapture:
    """从拉流地址解码音频，输出固定尺寸的 s16 mono PCM 块。"""

    def __init__(
        self,
        url: str,
        sample_rate: int = DEFAULT_SAMPLE_RATE,
        chunk_bytes: int = DEFAULT_CHUNK_BYTES,
    ):
        self.url = url
        self.sample_rate = sample_rate
        self.chunk_bytes = chunk_bytes
        self.container: Optional[av.container.InputContainer] = None
        self.stream: Optional[av.audio.stream.AudioStream] = None
        self.resampler: Optional[av.AudioResampler] = None
        self._buf = bytearray()

    def open(self) -> None:
        """打开拉流地址并定位音频轨。"""
        try:
            self.container = av.open(self.url, options=dict(_AV_OPTIONS), timeout=(15, 15))
        except av.error.FFmpegError as exc:
            raise CaptureBroken(f"无法打开流地址: {exc}") from exc

        self.stream = next((s for s in self.container.streams if s.type == "audio"), None)
        if self.stream is None:
            self.close()
            raise CaptureBroken("流中没有音频轨（可能视频源异常）")

        self._frames = self.container.decode(self.stream)
        self.resampler = av.AudioResampler(format="s16", layout="mono", rate=self.sample_rate)
        self._buf = bytearray()

    def read_chunk(self) -> Optional[bytes]:
        """返回一个 s16 mono PCM 块；流正常结束时返回 None。"""
        while len(self._buf) < self.chunk_bytes:
            try:
                frame = next(self._frames)
            except StopIteration:
                break  # 正常读到 EOF
            except av.error.FFmpegError as exc:
                if self._buf:
                    break  # 已有缓冲，先返回
                raise CaptureBroken(f"解码失败: {exc}") from exc

            if self.resampler is None:
                raise CaptureBroken("捕获器未初始化")
            for rframe in self.resampler.resample(frame):
                self._buf.extend(rframe.to_ndarray().tobytes())

        if not self._buf:
            return None
        out = bytes(self._buf[: self.chunk_bytes])
        del self._buf[: self.chunk_bytes]
        return out

    def close(self) -> None:
        if self.container is not None:
            try:
                self.container.close()
            except Exception:
                pass
            self.container = None
