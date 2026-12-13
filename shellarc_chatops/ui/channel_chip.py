"""ChannelChip : ChannelView に並ぶ 1 チャンネル分の表示。クリックでそのチャンネルを開く。"""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QMenu, QApplication

from ..chat.models import ChannelInfo

from .styles import HEADER_PRIMARY, INTERACTIVE_NORMAL, TEXT_MUTED, TEXT_NORMAL, repolish


class ChannelChip(QFrame):
    clicked = Signal(str)               # room_id
    pivot_edit_requested = Signal(str)  # room_id

    def __init__(self, channel: ChannelInfo, can_manage: bool = False, parent=None):
        super().__init__(parent)
        self.can_manage = can_manage
        self.setObjectName("ChannelChip")
        self.channel = channel
        self._selected = False
        self._hover = False
        self._unread = 0
        self._highlight = 0
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedHeight(34)

        lay = QHBoxLayout(self)
        lay.setContentsMargins(8, 0, 8, 0)
        lay.setSpacing(6)
        self.hash_label = QLabel("🔒" if channel.encrypted else "#")
        self.hash_label.setObjectName("ChipHash")
        self.hash_label.setFixedWidth(20)
        self.hash_label.setAlignment(Qt.AlignCenter)
        self.name_label = QLabel(channel.name)
        self.name_label.setObjectName("ChipName")
        self.badge = QLabel()
        self.badge.setObjectName("ChipBadge")
        self.badge.setAlignment(Qt.AlignCenter)
        self.badge.setFixedHeight(16)
        self.badge.hide()
        lay.addWidget(self.hash_label)
        lay.addWidget(self.name_label, 1)
        lay.addWidget(self.badge)
        if channel.topic:
            self.setToolTip(channel.topic)
        self._apply()

    @property
    def room_id(self) -> str:
        return self.channel.room_id

    # ---- 状態 ----
    def set_selected(self, selected: bool) -> None:
        self._selected = selected
        if selected:
            self._unread = 0
            self._highlight = 0
        self._apply()

    def set_unread(self, count: int, highlight: int) -> None:
        if self._selected:
            count = highlight = 0
        self._unread, self._highlight = count, highlight
        self._apply()

    def _apply(self) -> None:
        self.setProperty("selected", self._selected)
        repolish(self)
        unread = self._unread > 0
        if self._selected:
            color, weight = HEADER_PRIMARY, 500
        elif unread:
            color, weight = HEADER_PRIMARY, 700
        elif self._hover:
            color, weight = TEXT_NORMAL, 500
        else:
            color, weight = TEXT_MUTED, 500
        self.name_label.setStyleSheet(f"color:{color}; font-size:15px; font-weight:{weight};")
        self.hash_label.setStyleSheet(
            f"color:{INTERACTIVE_NORMAL if (self._selected or self._hover) else TEXT_MUTED}; font-size:18px;")
        if self._highlight > 0:
            self.badge.setText(str(min(self._highlight, 99)))
            self.badge.show()
        else:
            self.badge.hide()

    # ---- イベント ----
    def enterEvent(self, ev):
        self._hover = True
        self._apply()
        super().enterEvent(ev)

    def leaveEvent(self, ev):
        self._hover = False
        self._apply()
        super().leaveEvent(ev)

    def mouseReleaseEvent(self, ev):
        if ev.button() == Qt.LeftButton and self.rect().contains(ev.position().toPoint()):
            self.clicked.emit(self.channel.room_id)
        super().mouseReleaseEvent(ev)

    def build_menu(self) -> QMenu:
        menu = QMenu(self)
        edit = menu.addAction("channel_pivot を設定…",
                              lambda: self.pivot_edit_requested.emit(self.channel.room_id))
        edit.setEnabled(self.can_manage)
        menu.addSeparator()
        menu.addAction("チャンネル ID をコピー",
                       lambda: QApplication.clipboard().setText(self.channel.room_id))
        return menu

    def contextMenuEvent(self, ev):
        self.build_menu().exec(ev.globalPos())
