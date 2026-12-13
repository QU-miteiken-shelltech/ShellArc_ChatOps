"""単体のチャットアプリとして起動する:  python -m shellarc_chatops"""

from __future__ import annotations

import sys

from PySide6.QtWidgets import QApplication

from .widget import ChatOpsWidget


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName("ChatOps")
    w = ChatOpsWidget()
    w.setWindowTitle("ChatOps")
    w.resize(1280, 800)
    w.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
