"""PySide6 主界面（现代化卡片布局）。"""
from __future__ import annotations

import os
from typing import Optional

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices, QTextCursor
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from ..config import load_config, save_config
from ..pipeline import PAUSE_LINE_PREFIX, Pipeline

_STYLE = """
* { font-family: "Microsoft YaHei UI", "PingFang SC", "Segoe UI", sans-serif; font-size: 13px; outline: none; }
QMainWindow { background: #f2f4f9; }
QWidget { color: #23283a; }
QFrame#card { background: #ffffff; border: 1px solid #e7eaf2; border-radius: 12px; }
QLabel#cardTitle { font-size: 14px; font-weight: 600; color: #23283a; }
QLabel#hint { color: #8a90a5; font-size: 12px; }
QLabel#subHint { color: #8a90a5; font-size: 12px; font-weight: 500; }
QLabel#appTitle { font-size: 20px; font-weight: 700; color: #23283a; }
QLabel#appSub { color: #8a90a5; font-size: 12px; }

QLineEdit, QComboBox, QSpinBox {
    background: #fbfcfe; border: 1px solid #d9deea; border-radius: 8px;
    padding: 7px 10px; selection-background-color: #c9d2ff;
}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus { border: 1px solid #4b5ef0; }
QComboBox::drop-down { border: none; width: 22px; }
QComboBox QAbstractItemView { background: #ffffff; border: 1px solid #e7eaf2; border-radius: 8px; selection-background-color: #eef0ff; }

QPushButton {
    background: #eef0f6; color: #23283a; border: none; border-radius: 8px;
    padding: 7px 16px; font-weight: 500;
}
QPushButton:hover { background: #e3e6f0; }
QPushButton:pressed { background: #d9ddea; }
QPushButton:disabled { color: #a6abc0; }
QPushButton#primary {
    background: #4b5ef0; color: #ffffff; font-weight: 600;
    padding: 9px 28px; border-radius: 9px;
}
QPushButton#primary:hover { background: #4052dd; }
QPushButton#primary:disabled { background: #aab0d9; color: #f4f5ff; }
QPushButton#help {
    background: transparent; color: #8a90a5; border: 1px solid #d9deea;
    border-radius: 999px; padding: 0; font-size: 13px; font-weight: 600;
}
QPushButton#help:hover { color: #4b5ef0; border-color: #4b5ef0; }

QCheckBox { spacing: 7px; color: #3a4056; }
QCheckBox::indicator {
    width: 16px; height: 16px; border-radius: 4px;
    border: 1px solid #c6cbd9; background: #ffffff;
}
QCheckBox::indicator:hover { border-color: #4b5ef0; }
QCheckBox::indicator:checked { background: #4b5ef0; border-color: #4b5ef0; }

/* 隐藏 QSpinBox 的上下箭头，保持输入框整洁 */
QSpinBox::up-button, QSpinBox::down-button { width: 0; height: 0; border: none; background: transparent; }
QSpinBox::up-arrow, QSpinBox::down-arrow { image: none; width: 0; height: 0; }

QPlainTextEdit {
    background: #fbfcfe; border: 1px solid #e7eaf2; border-radius: 10px;
    padding: 10px; selection-background-color: #c9d2ff;
}
QPlainTextEdit:focus { border: 1px solid #4b5ef0; }

/* 流式/拼接两栏之间的竖向分隔线 */
QSplitter::handle:horizontal { background: #e7eaf2; }

QStatusBar { background: transparent; color: #8a90a5; }
QStatusBar::item { border: none; }

QScrollBar:vertical { background: transparent; width: 8px; }
QScrollBar::handle:vertical { background: #d3d8e6; border-radius: 4px; min-height: 30px; }
QScrollBar::add-line, QScrollBar::sub-line { height: 0; }
QScrollBar::add-page, QScrollBar::sub-page { background: transparent; }
"""


class MainWindow(QMainWindow):
    """抖音直播实时转写 + MP3 录制主窗口。"""

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.cfg = load_config()
        self.pipeline: Optional[Pipeline] = None

        self.setWindowTitle("DouyinLiveASR - 抖音直播实时转写")
        self.resize(960, 760)
        self.setStyleSheet(_STYLE)

        self._build_ui()
        self._load_settings()

    # ------------------------------------------------------------------ #
    # UI 构建
    # ------------------------------------------------------------------ #
    @staticmethod
    def _make_card(parent: Optional[QWidget] = None) -> QFrame:
        card = QFrame(parent)
        card.setObjectName("card")
        return card

    def _build_ui(self) -> None:
        central = QWidget(self)
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(20, 16, 20, 16)
        root.setSpacing(12)

        # ---------- 顶部标题 ----------
        header = QHBoxLayout()
        title_col = QVBoxLayout()
        title_col.setSpacing(2)
        app_title = QLabel("DouyinLiveASR")
        app_title.setObjectName("appTitle")
        app_sub = QLabel("抖音直播 · 实时语音转写与录音")
        app_sub.setObjectName("appSub")
        title_col.addWidget(app_title)
        title_col.addWidget(app_sub)
        header.addLayout(title_col)
        header.addStretch(1)
        root.addLayout(header)

        # ---------- 卡片：直播间 ----------
        card_room = self._make_card()
        room_layout = QVBoxLayout(card_room)
        room_layout.setContentsMargins(16, 12, 16, 16)
        room_layout.setSpacing(10)
        room_title = QLabel("直播间")
        room_title.setObjectName("cardTitle")
        room_layout.addWidget(room_title)

        row_url = QHBoxLayout()
        row_url.setSpacing(8)
        self.url_edit = QLineEdit()
        self.url_edit.setPlaceholderText(
            "粘贴抖音直播间链接：live.douyin.com/xxx、v.douyin.com/xxx 或 douyin.com/user/xxx"
        )
        row_url.addWidget(self.url_edit, 1)
        self.start_btn = QPushButton("开始")
        self.start_btn.setObjectName("primary")
        self.start_btn.setMinimumWidth(140)
        self.start_btn.clicked.connect(self._on_start)
        row_url.addWidget(self.start_btn)
        room_layout.addLayout(row_url)
        root.addWidget(card_room)

        # ---------- 卡片：实时转写（流式 + 拼接双区） ----------
        card_asr = self._make_card()
        asr_layout = QVBoxLayout(card_asr)
        asr_layout.setContentsMargins(16, 12, 16, 16)
        asr_layout.setSpacing(8)
        asr_header = QHBoxLayout()
        asr_title = QLabel("实时转写")
        asr_title.setObjectName("cardTitle")
        asr_header.addWidget(asr_title)
        asr_hint = QLabel("左：逐块流式输出；右：静音切句后的完整句子（含标点）")
        asr_hint.setObjectName("hint")
        asr_header.addWidget(asr_hint)
        asr_header.addStretch(1)
        asr_layout.addLayout(asr_header)

        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.setChildrenCollapsible(False)
        splitter.setHandleWidth(3)  # 竖向分隔线宽度
        self.stream_box = self._make_panel(splitter, "流式输出")
        self.sentence_box = self._make_panel(splitter, "拼接结果")
        splitter.setSizes([460, 460])
        asr_layout.addWidget(splitter, 1)
        root.addWidget(card_asr, 1)

        # ---------- 卡片：设置 ----------
        card_cfg = self._make_card()
        cfg_layout = QVBoxLayout(card_cfg)
        cfg_layout.setContentsMargins(16, 12, 16, 16)
        cfg_layout.setSpacing(8)
        cfg_title = QLabel("设置")
        cfg_title.setObjectName("cardTitle")
        cfg_layout.addWidget(cfg_title)

        row1 = QHBoxLayout()
        row1.setSpacing(16)
        self.prefer_hls_check = QCheckBox("优先 HLS")
        row1.addWidget(self.prefer_hls_check)
        hls_help = QPushButton("?")
        hls_help.setObjectName("help")
        hls_help.setFixedSize(22, 22)
        hls_help.setToolTip("点击查看 HLS 说明")
        hls_help.clicked.connect(self._on_hls_help)
        row1.addWidget(hls_help)
        row1.addSpacing(8)
        self.record_mp3_check = QCheckBox("保存 MP3 录音")
        self.record_mp3_check.setToolTip("勾选后把直播音频保存为 MP3 文件；仅勾掉则只做实时转写")
        row1.addWidget(self.record_mp3_check)
        self.use_punct_check = QCheckBox("启用标点恢复")
        self.use_punct_check.setToolTip("句子拼接后使用标点模型（轻量版 ct-punc-c）补全标点，首次运行需下载约 200MB")
        row1.addWidget(self.use_punct_check)
        self.pause_check = QCheckBox("停顿检测")
        self.pause_check.setToolTip("静音超过阈值时，在拼接结果中插入 （停顿xx秒） 标记")
        row1.addWidget(self.pause_check)
        row1.addWidget(QLabel("停顿阈值:"))
        self.pause_spin = QDoubleSpinBox()
        self.pause_spin.setRange(1.0, 60.0)
        self.pause_spin.setSingleStep(0.5)
        self.pause_spin.setSuffix(" s")
        self.pause_check.toggled.connect(self.pause_spin.setEnabled)
        row1.addWidget(self.pause_spin)
        row1.addStretch(1)
        cfg_layout.addLayout(row1)

        row2 = QHBoxLayout()
        row2.setSpacing(8)
        row2.addWidget(QLabel("保存目录:"))
        self.save_dir_edit = QLineEdit()
        row2.addWidget(self.save_dir_edit, 1)
        browse_btn = QPushButton("浏览")
        browse_btn.clicked.connect(self._on_browse_dir)
        row2.addWidget(browse_btn)
        open_btn = QPushButton("打开目录")
        open_btn.clicked.connect(self._on_open_dir)
        row2.addWidget(open_btn)
        cfg_layout.addLayout(row2)

        row3 = QHBoxLayout()
        row3.setSpacing(8)
        self.ts_check = QCheckBox("显示时间戳")
        self.ts_check.setToolTip("转写输出与字幕中是否带 [HH:MM:SS] 时间线")
        row3.addWidget(self.ts_check)
        row3.addSpacing(12)
        row3.addWidget(QLabel("模型设备:"))
        self.device_combo = QComboBox()
        self.device_combo.addItems(["cpu", "cuda"])
        row3.addWidget(self.device_combo)
        row3.addSpacing(12)
        row3.addWidget(QLabel("检测间隔:"))
        self.poll_spin = QSpinBox()
        self.poll_spin.setRange(15, 600)
        self.poll_spin.setSuffix(" s")
        row3.addWidget(self.poll_spin)
        row3.addSpacing(12)
        row3.addWidget(QLabel("抖音 Cookie:"))
        self.cookie_edit = QLineEdit()
        self.cookie_edit.setPlaceholderText("选填：浏览器中的抖音 Cookie（含 ttwid），可降低风控概率")
        row3.addWidget(self.cookie_edit, 1)
        cfg_layout.addLayout(row3)
        root.addWidget(card_cfg)

        # ---------- 卡片：日志 ----------
        card_log = self._make_card()
        log_layout = QVBoxLayout(card_log)
        log_layout.setContentsMargins(16, 12, 16, 16)
        log_layout.setSpacing(8)
        log_title = QLabel("日志")
        log_title.setObjectName("cardTitle")
        log_layout.addWidget(log_title)
        self.log_box = QPlainTextEdit()
        self.log_box.setReadOnly(True)
        self.log_box.setMaximumBlockCount(2000)
        self.log_box.setFixedHeight(120)
        log_layout.addWidget(self.log_box)
        root.addWidget(card_log)

        # ---------- 状态栏 ----------
        self.status_label = QLabel("就绪")
        self.statusBar().addWidget(self.status_label, 1)
        self.backlog_label = QLabel("积压：-")
        self.backlog_label.setToolTip("待处理音频块数（估算）。数字持续增大说明机器处理速度跟不上直播，识别会越来越滞后")
        self.statusBar().addPermanentWidget(self.backlog_label)
        self.autosave_label = QLabel("上次保存：-")
        self.autosave_label.setToolTip("字幕自动保存时间（每 60 秒保存一次）")
        self.statusBar().addPermanentWidget(self.autosave_label)
        self.record_label = QLabel("")
        self.statusBar().addPermanentWidget(self.record_label)

    def _make_panel(self, splitter: QSplitter, caption: str) -> QPlainTextEdit:
        panel = QWidget()
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        cap = QLabel(caption)
        cap.setObjectName("subHint")
        layout.addWidget(cap)
        box = QPlainTextEdit()
        box.setReadOnly(True)
        box.setPlaceholderText("等待识别结果...")
        box.setMaximumBlockCount(500)  # 限制最大行数，避免长时间运行后文本过长
        layout.addWidget(box, 1)
        splitter.addWidget(panel)
        return box

    # ------------------------------------------------------------------ #
    # 设置加载/保存
    # ------------------------------------------------------------------ #
    def _load_settings(self) -> None:
        self.url_edit.setText(self.cfg.get("live_url", ""))
        self.cookie_edit.setText(self.cfg.get("cookies", ""))
        self.prefer_hls_check.setChecked(bool(self.cfg.get("prefer_hls", False)))
        self.record_mp3_check.setChecked(bool(self.cfg.get("record_mp3", True)))
        self.use_punct_check.setChecked(bool(self.cfg.get("use_punct", True)))
        self.pause_check.setChecked(bool(self.cfg.get("pause_detection", True)))
        self.pause_spin.setValue(float(self.cfg.get("pause_threshold", 2.0)))
        self.pause_spin.setEnabled(self.pause_check.isChecked())
        self.ts_check.setChecked(bool(self.cfg.get("show_timestamp", True)))
        self.save_dir_edit.setText(self.cfg.get("save_dir", ""))
        self.device_combo.setCurrentText(self.cfg.get("model_device", "cpu"))
        self.poll_spin.setValue(int(self.cfg.get("poll_interval", 60)))

    def _collect_config(self) -> dict:
        cfg = dict(self.cfg)
        cfg["live_url"] = self.url_edit.text().strip()
        cfg["cookies"] = self.cookie_edit.text().strip()
        cfg["prefer_hls"] = self.prefer_hls_check.isChecked()
        cfg["record_mp3"] = self.record_mp3_check.isChecked()
        cfg["use_punct"] = self.use_punct_check.isChecked()
        cfg["pause_detection"] = self.pause_check.isChecked()
        cfg["pause_threshold"] = self.pause_spin.value()
        cfg["show_timestamp"] = self.ts_check.isChecked()
        cfg["save_dir"] = self.save_dir_edit.text().strip()
        cfg["model_device"] = self.device_combo.currentText()
        cfg["poll_interval"] = self.poll_spin.value()
        return cfg

    def _save_settings(self, cfg: dict) -> None:
        self.cfg = cfg
        save_config(cfg)

    # ------------------------------------------------------------------ #
    # 事件
    # ------------------------------------------------------------------ #
    def _on_browse_dir(self) -> None:
        path = QFileDialog.getExistingDirectory(self, "选择保存目录", self.save_dir_edit.text() or os.path.expanduser("~"))
        if path:
            self.save_dir_edit.setText(path)

    def _on_open_dir(self) -> None:
        path = self.save_dir_edit.text().strip()
        if path and os.path.isdir(path):
            QDesktopServices.openUrl(QUrl.fromLocalFile(path))
        else:
            self.status_label.setText("保存目录不存在，请先选择有效目录")

    def _on_hls_help(self) -> None:
        QMessageBox.information(
            self,
            "关于 HLS",
            "HLS 是一种直播分片协议：直播被切成几秒一个的小文件，"
            "由 m3u8 索引文件不断更新，播放端按序下载拼接。\n\n"
            "● 优点：每个分片独立下载、可重试，网络抖动不易断流\n"
            "● 缺点：比 FLV 多几秒延迟\n\n"
            "默认用 FLV（低延迟）。若经常断流重连，建议勾选“优先 HLS”。",
        )

    def _on_start(self) -> None:
        if self.pipeline is not None and self.pipeline.isRunning():
            # 停止
            self.pipeline.request_stop()
            self.start_btn.setEnabled(False)
            self.start_btn.setText("正在停止...")
            return

        cfg = self._collect_config()
        if not cfg["live_url"]:
            self.status_label.setText("请先输入直播间链接")
            return
        if not cfg["save_dir"]:
            self.status_label.setText("请选择保存目录")
            return
        self._save_settings(cfg)

        self._set_ui_enabled(False)
        self.stream_box.clear()
        self.sentence_box.clear()
        self.log_box.clear()
        self.status_label.setText("启动中...")

        self.pipeline = Pipeline(cfg)
        self.pipeline.sig_live.connect(self._on_live)
        self.pipeline.sig_checking.connect(self._on_checking)
        self.pipeline.sig_recording.connect(self._on_recording)
        self.pipeline.sig_transcript.connect(self._on_stream)
        self.pipeline.sig_sentence.connect(self._on_sentence)
        self.pipeline.sig_pause_update.connect(self._on_pause_update)
        self.pipeline.sig_backlog.connect(self._on_backlog)
        self.pipeline.sig_autosave.connect(self._on_autosave)
        self.pipeline.sig_log.connect(self._on_log)
        self.pipeline.sig_error.connect(self._on_error)
        self.pipeline.finished.connect(self._on_finished)
        self.pipeline.start()

    def _on_live(self, is_live: bool, anchor: str) -> None:
        if is_live:
            self.status_label.setText(f"直播中：{anchor}")
        else:
            self.status_label.setText(f"未开播：{anchor or '未知'}")

    def _on_checking(self, text: str) -> None:
        self.status_label.setText(text)

    def _on_recording(self, recording: bool, path: str) -> None:
        if recording:
            self.record_label.setText(f"● 录制中：{os.path.basename(path)}")
            self.record_label.setToolTip(path)
        else:
            self.record_label.setText("")
            self.record_label.setToolTip("")

    def _on_stream(self, text: str) -> None:
        self._append(self.stream_box, text)

    def _on_sentence(self, text: str) -> None:
        self._append(self.sentence_box, text)

    def _on_pause_update(self, text: str) -> None:
        """停顿行就地更新：可靠替换拼接区最后一行（若该行是停顿标记）。

        注意：不能用 QTextCursor(block)+BlockUnderCursor，它会连带选中上一行的
        段落分隔符，把新值拼进前一行导致停顿标记成串；这里改为从文档末尾
        向行首选中（KeepAnchor）再删除插入。
        """
        doc = self.sentence_box.document()
        if not doc.lastBlock().text().startswith(PAUSE_LINE_PREFIX):
            self._append(self.sentence_box, text)
            return
        cursor = QTextCursor(doc)
        cursor.movePosition(QTextCursor.MoveOperation.End)
        cursor.movePosition(
            QTextCursor.MoveOperation.StartOfBlock, QTextCursor.MoveMode.KeepAnchor
        )
        cursor.removeSelectedText()
        cursor.insertText(text)
        scroll = self.sentence_box.verticalScrollBar()
        scroll.setValue(scroll.maximum())

    def _on_backlog(self, blocks: int) -> None:
        """更新状态栏右下角的积压水位。"""
        if blocks < 0:
            self.backlog_label.setText("积压：-")
            self.backlog_label.setStyleSheet("")
            return
        self.backlog_label.setText(f"积压：{blocks} 块")
        if blocks >= 30:
            self.backlog_label.setStyleSheet("color:#e8463a; font-weight:600;")
        elif blocks >= 15:
            self.backlog_label.setStyleSheet("color:#efaa17; font-weight:600;")
        else:
            self.backlog_label.setStyleSheet("")

    def _on_autosave(self, timestamp: str) -> None:
        """更新状态栏右下角的自动保存时间。"""
        self.autosave_label.setText(f"上次保存：{timestamp}")

    @staticmethod
    def _append(box: QPlainTextEdit, text: str) -> None:
        box.appendPlainText(text)
        scroll = box.verticalScrollBar()
        scroll.setValue(scroll.maximum())

    def _on_log(self, level: str, message: str) -> None:
        prefix = {"INFO": "", "WARN": "[警告] ", "ERROR": "[错误] "}.get(level, "")
        self.log_box.appendPlainText(f"{prefix}{message}")

    def _on_error(self, message: str) -> None:
        self.log_box.appendPlainText(f"[错误] {message}")
        self.status_label.setText(f"错误：{message}")

    def _on_finished(self) -> None:
        self._set_ui_enabled(True)
        self.start_btn.setText("开始")
        files = self.pipeline.session_files if self.pipeline is not None else []
        if files:
            save_dir = os.path.dirname(files[0])
            self.status_label.setText(f"已保存 {len(files)} 个录音文件到：{save_dir}")
            self.log_box.appendPlainText(f"[提示] 录音文件已保存到：{save_dir}")
        else:
            self.status_label.setText("已停止（未检测到开播，未产生录制文件）")
            self.log_box.appendPlainText(
                "[提示] 本次运行未产生录制文件：可能主播未开播，或未到检测间隔。"
                "可点击\"打开目录\"查看保存位置。"
            )

    def _set_ui_enabled(self, enabled: bool) -> None:
        for widget in (
            self.url_edit,
            self.cookie_edit,
            self.prefer_hls_check,
            self.record_mp3_check,
            self.use_punct_check,
            self.pause_check,
            self.ts_check,
            self.save_dir_edit,
            self.device_combo,
            self.poll_spin,
        ):
            widget.setEnabled(enabled)
        self.pause_spin.setEnabled(enabled and self.pause_check.isChecked())
        self.start_btn.setEnabled(True)
        self.start_btn.setText("开始" if enabled else "停止")

    def closeEvent(self, event) -> None:  # noqa: N802
        if self.pipeline is not None and self.pipeline.isRunning():
            self.pipeline.request_stop()
            self.pipeline.wait(8000)
        super().closeEvent(event)
