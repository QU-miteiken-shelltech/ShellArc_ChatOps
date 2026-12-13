"""MskSideBar : 画面右側のサイドエリア (中身はユーザーが実装)。"""

from __future__ import annotations

from PySide6.QtWidgets import QWidget, QHBoxLayout, QVBoxLayout, QLabel


class MskSideBar(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("MskSideBar")
        lo = QVBoxLayout(self)
        lo.addWidget(QLabel("Hello"))
        self.setLayout(lo)
