"""MP3 分片录制模块。

将 16kHz 单声道 s16 PCM 编码为 MP3 落盘（PyAV / libmp3lame）。
若运行环境的 PyAV wheel 未包含 libmp3lame 编码器，则自动回退为 WAV（pcm_s16le）。
"""
from __future__ import annotations

import os

import av
import numpy as np

DEFAULT_BITRATE = 192_000


class RecorderError(Exception):
    """录制器异常。"""


class MP3Recorder:
    """PCM -> MP3（或 WAV）录制器。"""

    def __init__(self, path: str, sample_rate: int = 16000, bitrate: int = DEFAULT_BITRATE):
        self.sample_rate = sample_rate
        self.format: str = "mp3"
        self.path = path
        self.container = None
        self.stream = None
        try:
            self.container = av.open(path, "w", format="mp3")
            self.stream = self.container.add_stream("mp3", rate=sample_rate)
            self.stream.bit_rate = bitrate
        except Exception:
            # libmp3lame 不可用时回退 WAV
            if self.container is not None:
                try:
                    self.container.close()
                except Exception:
                    pass
            self.format = "wav"
            self.path = os.path.splitext(path)[0] + ".wav"
            self.container = av.open(self.path, "w", format="wav")
            self.stream = self.container.add_stream("pcm_s16le", rate=sample_rate)

    def write(self, pcm: bytes) -> None:
        """写入一帧 s16 mono PCM 数据。"""
        if not pcm:
            return
        arr = np.frombuffer(pcm, dtype=np.int16).reshape(1, -1)  # PyAV: (声道, 采样数)
        frame = av.AudioFrame.from_ndarray(arr, format="s16", layout="mono")
        frame.sample_rate = self.sample_rate
        for packet in self.stream.encode(frame):
            self.container.mux(packet)

    def close(self) -> None:
        """刷新编码器缓冲并关闭文件。"""
        try:
            for packet in self.stream.encode(None):
                self.container.mux(packet)
        finally:
            self.container.close()
