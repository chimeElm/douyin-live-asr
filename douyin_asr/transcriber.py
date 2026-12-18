"""Paraformer-zh-streaming 流式语音识别。

使用 FunASR 的流式中文模型，按 600ms 音频块增量推理，实时输出识别文本。
- feed(pcm)：送入 16kHz s16 mono PCM，返回本次累积输出的文本（无则 None）
- flush()：会话结束时冲刷缓存，返回尾部文本
"""
from __future__ import annotations

from typing import Optional

import numpy as np

from .utils import setup_logger

logger = setup_logger()


class TranscriberError(Exception):
    """转写器异常（模型加载失败等）。"""


class Transcriber:
    """funasr paraformer-zh-streaming 流式转写器。"""

    SAMPLE_RATE = 16000

    def __init__(
        self,
        model_name: str = "paraformer-zh-streaming",
        device: str = "cpu",
        chunk_ms: int = 600,
        use_punct: bool = True,
    ):
        self.model_name = model_name
        self.device = device
        self.use_punct = use_punct
        if chunk_ms == 600:
            self.chunk_size = [5, 10, 5]
        elif chunk_ms == 480:
            self.chunk_size = [0, 8, 4]
        else:
            raise ValueError(f"不支持的推理块时长: {chunk_ms}ms（仅支持 480/600）")
        # 每个 chunk 对应 chunk_size[1]*960 个采样点（每 10ms 960 点 @16k）
        self.chunk_stride = self.chunk_size[1] * 960
        self.encoder_chunk_look_back = 4
        self.decoder_chunk_look_back = 1
        self._model = None
        self._punc_model = None
        self.has_punc = False
        self._cache = {}
        self._buf = np.empty(0, dtype=np.float32)

    def load(self, progress_cb=None) -> None:
        """加载模型（首次会从 ModelScope 下载，较耗时，请在后台线程调用）。

        progress_cb: 可选回调，按阶段上报加载进度（ASR 模型 -> 标点模型 -> 就绪），
                     用于界面状态栏分阶段提示。
        """
        def _report(msg: str) -> None:
            if progress_cb is not None:
                try:
                    progress_cb(msg)
                except Exception:
                    pass

        try:
            from funasr import AutoModel
        except ImportError as exc:
            raise TranscriberError(
                "未安装 funasr，请先执行: pip install funasr torch torchaudio modelscope"
            ) from exc
        _report("正在加载流式转写模型（首次运行需下载模型，请耐心等待）...")
        try:
            self._model = AutoModel(
                model=self.model_name,
                device=self.device,
                disable_update=True,
                disable_pbar=True,
            )
        except Exception as exc:
            raise TranscriberError(f"ASR 模型加载失败: {exc}") from exc
        if self.use_punct:
            _report("正在加载标点恢复模型...")
            try:
                # ct-punc-c 为轻量标点模型（约两百 MB）；ct-punc 为 1.1GB 的 large 版，
                # 对纯文本标点恢复任务性价比过低，故默认选用轻量版。
                self._punc_model = AutoModel(
                    model="ct-punc-c",
                    device=self.device,
                    disable_update=True,
                    disable_pbar=True,
                )
                self.has_punc = True
            except Exception as exc:
                # 标点恢复是增强项：加载失败降级为无标点输出，不影响主流程
                self.has_punc = False
                self._punc_model = None
                logger.warning("标点恢复模型(ct-punc-c)加载失败，已降级为无标点输出: %s", exc)
        _report("模型加载完成")

    def feed(self, pcm: bytes) -> Optional[str]:
        """送入一段 s16 mono PCM，返回累积输出的文本（无输出则 None）。"""
        if self._model is None or not pcm:
            return None
        chunk = np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32768.0
        self._buf = np.concatenate((self._buf, chunk))

        texts: list[str] = []
        while len(self._buf) >= self.chunk_stride:
            piece = self._buf[: self.chunk_stride]
            self._buf = self._buf[self.chunk_stride :]
            texts.append(self._decode(piece, is_final=False))
        return self._join(texts)

    def flush(self) -> Optional[str]:
        """会话结束：把剩余音频补齐并做最终推理，返回尾部文本。"""
        if self._model is None or (not self._cache and len(self._buf) == 0):
            return None
        pad = self.chunk_stride - len(self._buf)
        piece = np.pad(self._buf, (0, max(pad, 0))) if pad > 0 else self._buf
        self._buf = np.empty(0, dtype=np.float32)
        try:
            return self._decode(piece, is_final=True) or None
        finally:
            self._cache = {}

    def restore_punct(self, text: str) -> str:
        """对标点恢复模型可用时给文本补标点；否则原样返回。"""
        if not self.has_punc or not text:
            return text
        try:
            res = self._punc_model.generate(input=text)
            if res and res[0].get("text"):
                return str(res[0]["text"]).strip()
        except Exception as exc:
            logger.warning("标点恢复失败，使用原文: %s", exc)
        return text

    def _decode(self, piece: np.ndarray, is_final: bool) -> str:
        res = self._model.generate(
            input=piece,
            cache=self._cache,
            is_final=is_final,
            chunk_size=self.chunk_size,
            encoder_chunk_look_back=self.encoder_chunk_look_back,
            decoder_chunk_look_back=self.decoder_chunk_look_back,
        )
        if res and res[0].get("text"):
            return str(res[0]["text"]).strip()
        return ""

    @staticmethod
    def _join(texts: list[str]) -> Optional[str]:
        out = "".join(t for t in texts if t)
        return out or None
