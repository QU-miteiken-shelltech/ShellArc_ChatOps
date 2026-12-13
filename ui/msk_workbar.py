"""MskWorkBar : MessageTypeBar の真下にあるエリア (中身はユーザーが実装)。"""

from __future__ import annotations

from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout,
    QPushButton, QLabel
)


class MskWorkBar(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("MskWorkBar")
        lo = QVBoxLayout(self)
        lo.addWidget(QLabel("Hello"))
        btn = QPushButton("test")
        btn.clicked.connect(self.test)
        lo.addWidget(btn)
        self.setLayout(lo)

    def test(self):
        print("Test")
