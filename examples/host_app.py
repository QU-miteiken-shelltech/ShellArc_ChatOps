"""ChatOpsWidget を組み込むアプリの例:  python examples/host_app.py

サイドと下に自作ウィジェットを差し込み、channel_pivot だけでチャットと連携します。
"""

from __future__ import annotations

import sys

from PySide6.QtWidgets import (
    QApplication, QHBoxLayout, QLabel, QLineEdit, QMainWindow, QPushButton, QVBoxLayout, QWidget,
)

from shellarc_chatops import ChatOpsWidget


class SideBar(QWidget):
    def __init__(self):
        super().__init__()
        self.setFixedWidth(240)
        self.label = QLabel()
        self.label.setWordWrap(True)
        lay = QVBoxLayout(self)
        lay.addWidget(self.label)
        lay.addStretch(1)

    def show_pivot(self, pivot: str) -> None:
        self.label.setText(f"channel_pivot:\n{pivot or '(未設定)'}")


class WorkBar(QWidget):
    def __init__(self):
        super().__init__()
        self.edit = QLineEdit()
        self.edit.setPlaceholderText("channel_pivot")
        self.save = QPushButton("このチャンネルに設定")
        self.open = QPushButton("この値のチャンネルを開く")
        lay = QHBoxLayout(self)
        for w in (self.edit, self.save, self.open):
            lay.addWidget(w)


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("ChatOps 組み込み例")
        self.resize(1400, 850)
        side, bar = SideBar(), WorkBar()
        # 参加する Space を固定する場合は space="#myteam:matrix.org" も渡す
        chat = ChatOpsWidget(bottom_widget=bar, side_widget=side)
        self.setCentralWidget(chat)

        chat.channel_pivot_changed.connect(side.show_pivot)
        chat.channel_pivot_changed.connect(bar.edit.setText)
        side.show_pivot(chat.channel_pivot)
        bar.save.clicked.connect(lambda: chat.set_channel_pivot(bar.edit.text()))
        bar.open.clicked.connect(lambda: chat.open_channel_pivot(bar.edit.text()))


if __name__ == "__main__":
    app = QApplication(sys.argv)
    win = MainWindow()
    win.show()
    sys.exit(app.exec())
