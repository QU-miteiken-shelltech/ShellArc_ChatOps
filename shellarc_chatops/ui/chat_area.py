"""ChatArea : チャンネルを開いたときにメッセージが流れるメインエリア。

* TimelineStore のシグナルを受けて MessageWidget を追加・更新・削除
* 同じ人の 7 分以内の連続投稿はまとめ表示 (Discord と同じ)
* 日をまたぐと日付区切りを表示
* 上端までスクロールすると過去ログを要求 (history_requested)
* 一番下を見ているときは新着で自動スクロール、過去ログ読み込み時は表示位置を維持

※ ご指定のクラス名 `CharArea` は `ChatArea` の誤字と判断しました。
   どちらの名前でも使えるよう、末尾に別名 `CharArea = ChatArea` を定義しています。
"""

from __future__ import annotations

import html

from PySide6.QtCore import QPoint, Qt, QTimer, Signal
from PySide6.QtWidgets import QLabel, QScrollArea, QVBoxLayout, QWidget

from ..chat.config import GROUP_WINDOW_MS
from ..chat.formatting import MessageRenderer
from ..chat.media_cache import MediaCache
from ..chat.models import ChatMessage, SendState
from ..chat.timeline_store import TimelineStore, widget_key

from .common import same_day
from .msg_widget import MessageWidget


class ChatArea(QScrollArea):
    history_requested = Signal(str)                  # room_id
    reply_requested = Signal(object)
    reaction_toggled = Signal(object, str)
    reaction_picker_requested = Signal(object, QPoint)
    delete_requested = Signal(object)
    download_requested = Signal(object, object)
    retry_requested = Signal(object)
    discard_requested = Signal(object)
    mention_clicked = Signal(str)
    near_bottom_changed = Signal(bool)
    jump_failed = Signal(str)                        # event_id

    def __init__(self, store: TimelineStore, renderer: MessageRenderer, media: MediaCache | None,
                 parent=None):
        super().__init__(parent)
        self.store = store
        self.renderer = renderer
        self.media = media
        self.room_id: str | None = None
        self.can_moderate = False
        self._widgets: dict[str, MessageWidget] = {}
        self._order: list[MessageWidget] = []
        self._pin_bottom = True
        self._keep_from_bottom: int | None = None
        self._adjusting = False
        self._replying_key: str | None = None

        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.body = QWidget()
        self.body.setObjectName("ChatAreaBody")
        self.vlay = QVBoxLayout(self.body)
        self.vlay.setContentsMargins(0, 0, 0, 16)
        self.vlay.setSpacing(0)
        self.vlay.addStretch(1)                       # index 0: 少ないときは下寄せ

        # index 1: チャンネルの先頭 (ようこそ表示 / 読み込み中)
        self.top_box = QWidget()
        tl = QVBoxLayout(self.top_box)
        tl.setContentsMargins(16, 16, 16, 8)
        tl.setSpacing(6)
        self.loading = QLabel("過去のメッセージを読み込み中…")
        self.loading.setObjectName("LoadingLabel")
        self.loading.setAlignment(Qt.AlignCenter)
        self.welcome_icon = QLabel("#")
        self.welcome_icon.setObjectName("WelcomeIcon")
        self.welcome_icon.setFixedSize(68, 68)
        self.welcome_icon.setAlignment(Qt.AlignCenter)
        self.welcome_title = QLabel()
        self.welcome_title.setObjectName("WelcomeTitle")
        self.welcome_text = QLabel()
        self.welcome_text.setObjectName("WelcomeText")
        self.welcome_text.setWordWrap(True)
        tl.addWidget(self.loading)
        tl.addWidget(self.welcome_icon)
        tl.addWidget(self.welcome_title)
        tl.addWidget(self.welcome_text)
        self.vlay.addWidget(self.top_box)
        self._base = 2   # メッセージの挿入位置オフセット

        self.setWidget(self.body)
        sb = self.verticalScrollBar()
        sb.rangeChanged.connect(self._on_range)
        sb.valueChanged.connect(self._on_value)
        self._keep_timer = QTimer(self)
        self._keep_timer.setSingleShot(True)
        self._keep_timer.timeout.connect(lambda: setattr(self, "_keep_from_bottom", None))

        store.message_added.connect(self._on_added)
        store.message_updated.connect(self._on_updated)
        store.message_removed.connect(self._on_removed)
        store.history_state_changed.connect(self._on_history_state)

    # ==================================================================
    # 公開 API
    # ==================================================================
    def set_room(self, room_id: str, name: str, topic: str = "") -> None:
        self._clear()
        self.room_id = room_id
        self._replying_key = None
        self.welcome_title.setText(f"#{html.escape(name)} へようこそ！")
        self.welcome_text.setText(f"これが #{name} チャンネルの始まりです。" + (f"\n{topic}" if topic else ""))
        self.setUpdatesEnabled(False)
        for msg in self.store.messages(room_id):
            w = self._make(msg)
            self._order.append(w)
            self.vlay.addWidget(w)
        self._regroup(range(len(self._order)))
        self.setUpdatesEnabled(True)
        self._on_history_state(room_id)
        self._pin_bottom = True
        QTimer.singleShot(0, self, self.scroll_to_bottom)

    def set_can_moderate(self, can: bool) -> None:
        self.can_moderate = can
        for w in self._order:
            w.can_moderate = can
            w.render()

    def refresh_all(self) -> None:
        """ロール色の変更などで全メッセージを描画し直す。"""
        for w in self._order:
            w.render()

    def scroll_to_bottom(self) -> None:
        sb = self.verticalScrollBar()
        self._adjusting = True
        sb.setValue(sb.maximum())
        self._adjusting = False

    def jump_to(self, event_id: str) -> bool:
        w = self._widgets.get(event_id) or next((x for x in self._order if x.msg.event_id == event_id), None)
        if w is None:
            return False
        self._pin_bottom = False
        self.ensureWidgetVisible(w, 0, 120)
        w.flash()
        return True

    def set_replying(self, msg: ChatMessage | None) -> None:
        if self._replying_key and self._replying_key in self._widgets:
            self._widgets[self._replying_key].set_replying(False)
        self._replying_key = widget_key(msg) if msg else None
        if self._replying_key and self._replying_key in self._widgets:
            self._widgets[self._replying_key].set_replying(True)

    def is_near_bottom(self) -> bool:
        sb = self.verticalScrollBar()
        return sb.value() >= sb.maximum() - 40

    # ==================================================================
    # Store からの通知
    # ==================================================================
    def _on_added(self, room_id: str, msg: ChatMessage, idx: int) -> None:
        if room_id != self.room_id:
            return
        idx = max(0, min(idx, len(self._order)))
        at_top = idx == 0 and len(self._order) > 0
        if at_top:
            sb = self.verticalScrollBar()
            self._keep_from_bottom = sb.maximum() - sb.value()
            self._keep_timer.start(400)
        w = self._make(msg)
        self._order.insert(idx, w)
        self.vlay.insertWidget(self._base + idx, w)
        self._regroup(range(idx, min(idx + 2, len(self._order))))
        if msg.sender == self.renderer.my_user_id and not msg.is_local and idx == len(self._order) - 1:
            self._pin_bottom = True  # 自分の送信は必ず最下部へ

    def _on_updated(self, room_id: str, msg: ChatMessage) -> None:
        if room_id != self.room_id:
            return
        key = widget_key(msg)
        w = self._widgets.get(key)
        if w is None:
            return
        w.update_message(msg)
        i = self._order.index(w)
        self._regroup(range(max(0, i), min(i + 2, len(self._order))))

    def _on_removed(self, room_id: str, key: str) -> None:
        if room_id != self.room_id:
            return
        w = self._widgets.pop(key, None)
        if w is None:
            return
        i = self._order.index(w)
        self._order.pop(i)
        w.setParent(None)
        w.deleteLater()
        self._regroup(range(max(0, i), min(i + 1, len(self._order))))

    def _on_history_state(self, room_id: str) -> None:
        if room_id != self.room_id:
            return
        tl = self.store.room(room_id)
        self.loading.setVisible(tl.history_loading)
        for w in (self.welcome_icon, self.welcome_title, self.welcome_text):
            w.setVisible(tl.reached_start)

    # ==================================================================
    # 内部
    # ==================================================================
    def _clear(self) -> None:
        for w in self._order:
            w.setParent(None)
            w.deleteLater()
        self._order.clear()
        self._widgets.clear()

    def _make(self, msg: ChatMessage) -> MessageWidget:
        w = MessageWidget(msg, self.renderer, self.media, self.can_moderate)
        w.reply_requested.connect(self.reply_requested)
        w.reaction_toggled.connect(self.reaction_toggled)
        w.reaction_picker_requested.connect(self.reaction_picker_requested)
        w.delete_requested.connect(self.delete_requested)
        w.download_requested.connect(self.download_requested)
        w.retry_requested.connect(self.retry_requested)
        w.discard_requested.connect(self.discard_requested)
        w.mention_clicked.connect(self.mention_clicked)
        w.reply_jump_requested.connect(self._on_reply_jump)
        self._widgets[widget_key(msg)] = w
        return w

    @staticmethod
    def _groupable(prev: ChatMessage, cur: ChatMessage) -> bool:
        if prev.is_system or cur.is_system:
            return False
        if prev.sender != cur.sender or prev.sender_name != cur.sender_name:
            return False
        if cur.reply_to is not None or prev.is_local != cur.is_local:
            return False
        if cur.author_tag != prev.author_tag:
            return False
        if cur.send_state == SendState.FAILED:
            return False
        return 0 <= cur.timestamp - prev.timestamp < GROUP_WINDOW_MS and same_day(prev.timestamp, cur.timestamp)

    def _regroup(self, indices) -> None:
        for i in indices:
            if not 0 <= i < len(self._order):
                continue
            w = self._order[i]
            prev = self._order[i - 1].msg if i > 0 else None
            show_date = prev is None or not same_day(prev.timestamp, w.msg.timestamp)
            w.set_show_date(show_date)
            w.set_compact(prev is not None and not show_date and self._groupable(prev, w.msg))

    def _on_reply_jump(self, event_id: str) -> None:
        if not self.jump_to(event_id):
            self.jump_failed.emit(event_id)  # 未読み込みの古いメッセージ

    def _on_range(self, _min: int, maximum: int) -> None:
        sb = self.verticalScrollBar()
        self._adjusting = True
        if self._keep_from_bottom is not None:
            sb.setValue(maximum - self._keep_from_bottom)
        elif self._pin_bottom:
            sb.setValue(maximum)
        self._adjusting = False

    def _on_value(self, value: int) -> None:
        if self._adjusting:
            return
        sb = self.verticalScrollBar()
        near = value >= sb.maximum() - 40
        if near != self._pin_bottom:
            self._pin_bottom = near
            self.near_bottom_changed.emit(near)
        if value < 300 and self.room_id:
            tl = self.store.room(self.room_id)
            if not tl.history_loading and not tl.reached_start:
                self.history_requested.emit(self.room_id)


# ご指定のクラス名 (CharArea) でも参照できるようにする別名
CharArea = ChatArea
