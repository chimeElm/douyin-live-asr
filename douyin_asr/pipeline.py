"""桌面端线程适配器。"""
from PySide6.QtCore import QThread, Signal

from .config import load_config
from .monitor import Monitor, PAUSE_LINE_PREFIX


class Pipeline(QThread):
    """直播监控 + 拉流 + 转写 + 录制 一体线程。"""

    # 信号：全部跨线程通过 Qt 队列投递到 GUI 线程
    sig_live = Signal(bool, str)          # (是否开播, 主播名)
    sig_checking = Signal(str)            # 状态文本（检测中/未开播/加载模型等）
    sig_recording = Signal(bool, str)     # (是否录制中, 文件路径)
    sig_transcript = Signal(str)          # 流式输出（实时，可能是不完整片段）
    sig_sentence = Signal(str)            # 拼接结果（静音切句 + 可选标点 + 停顿标记）
    sig_pause_update = Signal(str)        # 停顿行就地更新（时长持续增长，替换拼接区最后一行）
    sig_backlog = Signal(int)             # 待处理音频积压块数（-1 表示未在录制）
    sig_autosave = Signal(str)            # 字幕自动保存时间（HH:MM:SS）
    sig_log = Signal(str, str)            # (级别, 消息)
    sig_error = Signal(str)               # 致命错误

    def __init__(self, config=None, parent=None):
        super().__init__(parent)
        self.monitor = Monitor({**load_config(), **(config or {})}, self._publish)
        self.session_files = self.monitor.session_files

    def _publish(self, event, *args):
        getattr(self, "sig_" + event).emit(*args)

    def request_stop(self):
        self.monitor.request_stop()

    def run(self):
        self.monitor.run()
