"""DouyinLiveASR 入口。"""

import sys

from PySide6.QtWidgets import QApplication

from douyin_asr.ui.main_window import MainWindow


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName("DouyinLiveASR")
    window = MainWindow()
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
