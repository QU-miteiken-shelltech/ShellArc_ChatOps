"""ChannelView : 左側のチャンネル一覧サイドバー (Discord のチャンネルリスト相当)。

構成:
    ┌ サーバー名 ▾ (メニュー: チャンネル作成 / カテゴリー作成 / ロール管理 / …)
    ├ カテゴリー無しのチャンネル
    ├ ▾ カテゴリー名        ＋ (このカテゴリーにチャンネル作成)
    │   # channel ...
    └ ユーザーパネル (アバター・名前・⚙)
"""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QApplication, QFrame, QHBoxLayout, QLabel, QMenu, QScrollArea, QSizePolicy, QToolButton,
    QVBoxLayout, QWidget,
)

from ..chat.config import POWER_MODERATOR
from ..chat.models import CategoryInfo, SpaceStructure

from .channel_chip import ChannelChip
from .common import Avatar, clear_layout
from .styles import TEXT_MUTED, TEXT_NORMAL


class CategoryHeader(QFrame):
    toggled = Signal(str, bool)          # category_id, collapsed
    add_clicked = Signal(str)            # category_id

    def __init__(self, cat: CategoryInfo, collapsed: bool, can_manage: bool, parent=None):
        super().__init__(parent)
        self.setObjectName("CategoryHeader")
        self.cat = cat
        self.collapsed = collapsed
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedHeight(28)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(4, 8, 8, 0)
        lay.setSpacing(2)
        self.arrow = QLabel()
        self.arrow.setFixedWidth(12)
        self.name = QLabel(cat.name.upper())
        self.name.setObjectName("CategoryName")
        lay.addWidget(self.arrow)
        lay.addWidget(self.name, 1)
        if can_manage:
            add = QToolButton()
            add.setObjectName("CategoryAdd")
            add.setText("＋")
            add.setToolTip("チャンネルを作成")
            add.setCursor(Qt.PointingHandCursor)
            add.clicked.connect(lambda: self.add_clicked.emit(self.cat.room_id))
            lay.addWidget(add)
        self._paint(False)

    def _paint(self, hover: bool) -> None:
        color = TEXT_NORMAL if hover else TEXT_MUTED
        self.arrow.setText("›" if self.collapsed else "⌄")
        self.arrow.setStyleSheet(f"color:{color}; font-size:12px;")
        self.name.setStyleSheet(f"color:{color};")

    def enterEvent(self, ev):
        self._paint(True)
        super().enterEvent(ev)

    def leaveEvent(self, ev):
        self._paint(False)
        super().leaveEvent(ev)

    def mouseReleaseEvent(self, ev):
        if ev.button() == Qt.LeftButton:
            self.collapsed = not self.collapsed
            self._paint(True)
            self.toggled.emit(self.cat.room_id, self.collapsed)
        super().mouseReleaseEvent(ev)


class ChannelView(QFrame):
    channel_selected = Signal(str)
    create_channel_requested = Signal(object)     # category_id | None
    create_category_requested = Signal()
    bulk_create_requested = Signal()
    bulk_cancel_requested = Signal()
    pivot_edit_requested = Signal(str)            # room_id
    manage_roles_requested = Signal()
    refresh_requested = Signal()
    logout_requested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("ChannelView")
        self.setFixedWidth(240)
        self.structure: SpaceStructure | None = None
        self.current_room: str | None = None
        self._chips: dict[str, ChannelChip] = {}
        self._collapsed: set[str] = set()
        self._unread: dict[str, tuple[int, int]] = {}
        self._cat_widgets: dict[str, list[ChannelChip]] = {}

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # ---- サーバーヘッダー ----
        self.header = QToolButton()
        self.header.setObjectName("ServerHeader")
        self.header.setFixedHeight(48)
        self.header.setText("読み込み中…  ")
        self.header.setPopupMode(QToolButton.InstantPopup)
        self.header.setToolButtonStyle(Qt.ToolButtonTextOnly)
        self.header.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.header.setCursor(Qt.PointingHandCursor)
        self._menu = QMenu(self)
        self.act_channel = self._menu.addAction("＃  チャンネルを作成", lambda: self.create_channel_requested.emit(None))
        self.act_bulk = self._menu.addAction("🐍  Python で一括作成", lambda: self.bulk_create_requested.emit())
        self.act_bulk_cancel = self._menu.addAction("✕  一括作成を中止", lambda: self.bulk_cancel_requested.emit())
        self.act_bulk_cancel.setVisible(False)
        self.act_category = self._menu.addAction("📁  カテゴリーを作成", lambda: self.create_category_requested.emit())
        self.act_roles = self._menu.addAction("🛡  ロールの管理", lambda: self.manage_roles_requested.emit())
        self._menu.addSeparator()
        self._menu.addAction("🔗  サーバー ID をコピー", self._copy_space_id)
        self._menu.addAction("🔄  再読み込み", lambda: self.refresh_requested.emit())
        self.header.setMenu(self._menu)
        root.addWidget(self.header)

        # ---- チャンネルリスト ----
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.body = QWidget()
        self.body.setObjectName("ChannelListBody")
        self.list_layout = QVBoxLayout(self.body)
        self.list_layout.setContentsMargins(8, 8, 8, 8)
        self.list_layout.setSpacing(2)
        self.list_layout.addStretch(1)
        self.scroll.setWidget(self.body)
        root.addWidget(self.scroll, 1)

        # ---- ユーザーパネル ----
        panel = QFrame()
        panel.setObjectName("UserPanel")
        panel.setFixedHeight(52)
        pl = QHBoxLayout(panel)
        pl.setContentsMargins(8, 6, 8, 6)
        pl.setSpacing(8)
        self.avatar = Avatar(32)
        names = QVBoxLayout()
        names.setSpacing(0)
        self.user_name = QLabel("—")
        self.user_name.setObjectName("UserPanelName")
        self.user_id_label = QLabel("")
        self.user_id_label.setObjectName("UserPanelId")
        names.addWidget(self.user_name)
        names.addWidget(self.user_id_label)
        gear = QToolButton()
        gear.setObjectName("UserPanelButton")
        gear.setText("⚙")
        gear.setToolTip("ユーザー設定")
        gear.setPopupMode(QToolButton.InstantPopup)
        gm = QMenu(gear)
        gm.addAction("ユーザー ID をコピー", lambda: QApplication.clipboard().setText(self.user_id_label.toolTip()))
        gm.addSeparator()
        gm.addAction("ログアウト", lambda: self.logout_requested.emit())
        gear.setMenu(gm)
        pl.addWidget(self.avatar)
        pl.addLayout(names, 1)
        pl.addWidget(gear)
        root.addWidget(panel)

    # ------------------------------------------------------------------ 公開 API
    def set_user(self, user_id: str, display_name: str) -> None:
        self.avatar.set_user(user_id, display_name)
        self.user_name.setText(display_name)
        self.user_id_label.setText(user_id if len(user_id) < 26 else user_id[:24] + "…")
        self.user_id_label.setToolTip(user_id)

    def set_structure(self, st: SpaceStructure) -> None:
        self.structure = st
        self.header.setText(f"{st.name}  ⌄")
        self.header.setToolTip(st.topic or st.name)
        can_manage = st.my_power_level >= POWER_MODERATOR
        self.act_channel.setEnabled(can_manage)
        self.act_bulk.setEnabled(can_manage)
        self.act_category.setEnabled(can_manage)
        self.act_roles.setEnabled(can_manage)
        self._rebuild(can_manage)

    def set_bulk_running(self, running: bool) -> None:
        self.act_bulk.setVisible(not running)
        self.act_bulk_cancel.setVisible(running)

    def set_current(self, room_id: str | None) -> None:
        self.current_room = room_id
        for rid, chip in self._chips.items():
            chip.set_selected(rid == room_id)
        if room_id:
            self._unread[room_id] = (0, 0)

    def set_unread(self, room_id: str, count: int, highlight: int) -> None:
        self._unread[room_id] = (count, highlight)
        chip = self._chips.get(room_id)
        if chip is not None:
            chip.set_unread(count, highlight)

    def first_channel_id(self) -> str | None:
        if not self.structure:
            return None
        chans = self.structure.all_channels()
        return chans[0].room_id if chans else None

    # ------------------------------------------------------------------ 内部
    def _rebuild(self, can_manage: bool) -> None:
        clear_layout(self.list_layout)
        self._chips.clear()
        self._cat_widgets.clear()
        st = self.structure
        if st is None:
            return
        for ch in st.uncategorized:
            self._add_chip(ch, can_manage)
        for cat in st.categories:
            header = CategoryHeader(cat, cat.room_id in self._collapsed, can_manage)
            header.toggled.connect(self._on_toggle)
            header.add_clicked.connect(lambda cid: self.create_channel_requested.emit(cid))
            self.list_layout.addSpacing(8)
            self.list_layout.addWidget(header)
            chips = [self._add_chip(ch, can_manage) for ch in cat.channels]
            self._cat_widgets[cat.room_id] = chips
            self._apply_collapse(cat.room_id)
        if not st.all_channels():
            empty = QLabel("チャンネルがありません")
            empty.setStyleSheet(f"color:{TEXT_MUTED}; padding:8px;")
            self.list_layout.addWidget(empty)
        self.list_layout.addStretch(1)

    def _add_chip(self, ch, can_manage: bool) -> ChannelChip:
        chip = ChannelChip(ch, can_manage)
        chip.clicked.connect(self._on_chip_clicked)
        chip.pivot_edit_requested.connect(self.pivot_edit_requested)
        chip.set_selected(ch.room_id == self.current_room)
        n, hl = self._unread.get(ch.room_id, (0, 0))
        chip.set_unread(n, hl)
        self._chips[ch.room_id] = chip
        self.list_layout.addWidget(chip)
        return chip

    def _on_chip_clicked(self, room_id: str) -> None:
        self.set_current(room_id)
        self.channel_selected.emit(room_id)

    def _on_toggle(self, cat_id: str, collapsed: bool) -> None:
        if collapsed:
            self._collapsed.add(cat_id)
        else:
            self._collapsed.discard(cat_id)
        self._apply_collapse(cat_id)

    def _apply_collapse(self, cat_id: str) -> None:
        collapsed = cat_id in self._collapsed
        for chip in self._cat_widgets.get(cat_id, []):
            # Discord 同様、折りたたみ中でも選択中/未読のチャンネルは表示する
            n, _ = self._unread.get(chip.room_id, (0, 0))
            chip.setVisible(not collapsed or chip.room_id == self.current_room or n > 0)

    def _copy_space_id(self) -> None:
        if self.structure:
            QApplication.clipboard().setText(self.structure.space_id)
