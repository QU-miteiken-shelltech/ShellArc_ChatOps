"""ChatOpsUi : すべての UI 部品をまとめるトップレベルウィジェット。

    ┌──────────────┬────────────────────────────────┬──────────────┐
    │ ChannelView  │ ChannelHeader (# 名前 | トピック)  │              │
    │  (チャンネル  ├────────────────────────────────┤              │
    │   一覧)       │ ChatArea (メッセージ)            │ side_slot    │
    │  └ChannelChip│   └MessageWidget ...           │ (外部から注入) │
    │              ├────────────────────────────────┤              │
    │              │ MessageTypeBar (入力欄)          │              │
    │              │ bottom_slot (外部から注入)        │              │
    └──────────────┴────────────────────────────────┴──────────────┘

UI 部品とバックエンド (chat/) の配線もここで行います。
"""

from __future__ import annotations

import html

from PySide6.QtCore import QPoint, Qt, QTimer, Signal
from PySide6.QtGui import QCursor
from PySide6.QtWidgets import (
    QApplication, QFileDialog, QFrame, QHBoxLayout, QLabel, QMenu, QMessageBox, QVBoxLayout, QWidget,
)

from ..chat import session_store
from ..chat.chat_override import ChatOpChatOverride
from ..chat.config import POWER_MODERATOR
from ..chat.formatting import MessageRenderer
from ..chat.matrix_backend import MatrixBackend
from ..chat.media_cache import MediaCache
from ..chat.models import (
    Attachment, ChannelInfo, ChatMessage, MemberInfo, MentionTarget, RoleSet, SendState, SpaceStructure,
)
from ..chat.send_handler import ChatOpSendHandler
from ..chat.timeline_store import TimelineStore

from .channel_view import ChannelView
from .chat_area import ChatArea
from .dialogs import (
    BulkCreateDialog, ChannelPivotDialog, CreateCategoryDialog, CreateChannelDialog, RoleManagerDialog,
)
from .emoji_picker import EmojiPicker
from .msg_type_bar import MessageTypeBar
from .styles import APP_QSS


def _message_dict(m: ChatMessage) -> dict:
    return {
        "id": m.event_id,
        "sender": m.sender,
        "sender_name": m.sender_name,
        "timestamp": m.timestamp,
        "body": m.body,
        "msgtype": m.msgtype,
        "reply_to": m.reply_to.event_id if m.reply_to else None,
        "edited": m.edited,
        "encrypted": m.encrypted,
        "attachments": [{"name": a.name, "mimetype": a.mimetype, "size": a.size, "mxc_url": a.mxc_url}
                        for a in m.attachments],
        "reactions": {key: list(senders) for key, senders in m.reactions.items()},
    }


class ChannelHeader(QFrame):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("ChannelHeader")
        self.setFixedHeight(48)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(16, 0, 16, 0)
        lay.setSpacing(8)
        self.hash = QLabel("#")
        self.hash.setObjectName("ChannelHeaderHash")
        self.name = QLabel("")
        self.name.setObjectName("ChannelHeaderName")
        self.divider = QFrame()
        self.divider.setObjectName("HeaderDivider")
        self.divider.setFixedSize(1, 24)
        self.topic = QLabel("")
        self.topic.setObjectName("ChannelHeaderTopic")
        lay.addWidget(self.hash)
        lay.addWidget(self.name)
        lay.addWidget(self.divider)
        lay.addWidget(self.topic, 1)

    def set_channel(self, name: str, topic: str, encrypted: bool = False) -> None:
        self.hash.setText("🔒" if encrypted else "#")
        self.name.setText(name)
        self.topic.setText(topic)
        self.topic.setToolTip(topic)
        self.divider.setVisible(bool(topic))


class ChatOpsUi(QWidget):
    logout_finished = Signal()
    channel_pivot_changed = Signal()     # 開いているチャンネルの値が変わった可能性がある

    def __init__(self, backend: MatrixBackend, bottom_slot, side_slot, parent=None):
        super().__init__(parent)
        self.setObjectName("ChatOpsUi")

        # ---------------- バックエンド側オブジェクト ----------------
        self.backend = backend
        self.current_room: str | None = None
        self.structure: SpaceStructure | None = None
        self.roles = RoleSet()
        self._members: dict[str, list[MemberInfo]] = {}
        self._open_roles_when_ready = False

        self.store = TimelineStore(self)
        self.renderer = MessageRenderer(backend.name_of)
        self.renderer.my_user_id = backend.user_id
        self.media = MediaCache(backend, self)
        self.override = ChatOpChatOverride(self.store, lambda: self.current_room, self)
        self.send_handler = ChatOpSendHandler(backend, self.store, self.override, lambda: self.roles, self)

        # ---------------- UI 部品 ----------------
        self.channel_view = ChannelView()
        self.channel_header = ChannelHeader()
        self.status_banner = QLabel("")
        self.status_banner.setObjectName("StatusBanner")
        self.status_banner.hide()
        self.chat_area = ChatArea(self.store, self.renderer, self.media)
        self.type_bar = MessageTypeBar()
        self.type_bar.set_my_user_id(backend.user_id)

        # スタイルはチャット側の部品だけに当て、外部から注入されたウィジェットには影響させない。
        # ダイアログやメニューも chat_pane を親にしてスタイルを引き継ぐ。
        self.chat_pane = QWidget()
        self.chat_pane.setObjectName("ChatCenter")
        self.chat_pane.setAttribute(Qt.WA_StyledBackground, True)
        self.chat_pane.setStyleSheet(APP_QSS)
        self.channel_view.setStyleSheet(APP_QSS)
        cl = QVBoxLayout(self.chat_pane)
        cl.setContentsMargins(0, 0, 0, 0)
        cl.setSpacing(0)
        cl.addWidget(self.channel_header)
        cl.addWidget(self.status_banner)
        cl.addWidget(self.chat_area, 1)
        cl.addWidget(self.type_bar)

        center = QVBoxLayout()
        center.setSpacing(0)
        center.addWidget(self.chat_pane, 1)
        center.addWidget(bottom_slot)

        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        root.addWidget(self.channel_view)
        root.addLayout(center, 1)
        root.addWidget(side_slot)
        for slot in (bottom_slot, side_slot):
            slot.setVisible(slot.widget() is not None)

        self._read_timer = QTimer(self)
        self._read_timer.setSingleShot(True)
        self._read_timer.setInterval(800)
        self._read_timer.timeout.connect(self._send_read_marker)

        self._wire()
        self.channel_view.set_user(backend.user_id, backend.name_of(backend.user_id))
        # この画面が作られる前にチャンネル一覧の取得が終わっていた場合は、ここで反映する
        if backend.structure is not None:
            self._on_roles(backend.roles)
            self._on_structure(backend.structure)

    # ==================================================================
    # 配線
    # ==================================================================
    def _wire(self) -> None:
        b = self.backend
        b.login_succeeded.connect(self._on_login)
        b.structure_changed.connect(self._on_structure)
        b.channel_pivot_changed.connect(self._on_channel_pivot)
        b.roles_changed.connect(self._on_roles)
        b.members_changed.connect(self._on_members)
        b.unread_changed.connect(self._on_unread)
        b.timeline_events.connect(self._on_timeline)
        b.history_loaded.connect(self._on_history)
        b.history_failed.connect(self._on_history_failed)
        b.event_fetched.connect(self._on_event_fetched)
        b.reaction_sent.connect(self.store.apply_reaction)
        b.download_finished.connect(self._on_download_finished)
        b.error.connect(self._on_error)
        b.status.connect(self._on_status)
        b.logged_out.connect(self.logout_finished)

        self.store.reply_target_needed.connect(b.fetch_event)
        self.store.live_message.connect(self._on_live_message)

        cv = self.channel_view
        cv.channel_selected.connect(self.open_channel)
        cv.create_channel_requested.connect(self._create_channel)
        cv.create_category_requested.connect(self._create_category)
        cv.bulk_create_requested.connect(self._bulk_create)
        cv.bulk_cancel_requested.connect(b.cancel_bulk)
        b.bulk_running.connect(cv.set_bulk_running)
        b.bulk_finished.connect(self._on_bulk_finished)
        cv.pivot_edit_requested.connect(self._edit_pivot)
        cv.manage_roles_requested.connect(self._manage_roles)
        cv.refresh_requested.connect(b.request_refresh)
        cv.logout_requested.connect(self._logout)

        ca = self.chat_area
        ca.history_requested.connect(self.request_history)
        ca.reply_requested.connect(self._start_reply)
        ca.reaction_toggled.connect(self.toggle_reaction)
        ca.reaction_picker_requested.connect(self._open_reaction_picker)
        ca.delete_requested.connect(self._delete_message)
        ca.download_requested.connect(self._download)
        ca.retry_requested.connect(self.send_handler.retry)
        ca.discard_requested.connect(self._discard)
        ca.mention_clicked.connect(self._on_user_clicked)
        ca.jump_failed.connect(lambda _eid: self.override.post_system(
            "返信元のメッセージはまだ読み込まれていません。上にスクロールして過去のメッセージを読み込んでください。"))
        ca.near_bottom_changed.connect(lambda near: near and self._read_timer.start())

        tb = self.type_bar
        tb.send_requested.connect(self._on_send)
        tb.reply_cancelled.connect(lambda: self.chat_area.set_replying(None))

    # ==================================================================
    # バックエンドからの通知
    # ==================================================================
    def _on_login(self, user_id: str, name: str) -> None:
        self.renderer.my_user_id = user_id
        self.type_bar.set_my_user_id(user_id)
        self.channel_view.set_user(user_id, name)

    def _on_timeline(self, room_id: str, events: list) -> None:
        self.store.ingest(room_id, events, live=True)

    def _on_event_fetched(self, room_id: str, event_id: str, msg) -> None:
        self.store.provide_reply_target(room_id, msg, event_id)

    def _on_structure(self, st: SpaceStructure) -> None:
        self.structure = st
        self.channel_view.set_structure(st)
        self.chat_area.set_can_moderate(st.my_power_level >= POWER_MODERATOR)
        if st.space_id not in self._members:
            self.backend.fetch_members(st.space_id)
        ch = st.find_channel(self.current_room) if self.current_room else None
        if ch is not None:
            self.channel_header.set_channel(ch.name, ch.topic, ch.encrypted)
            self.channel_view.set_current(self.current_room)
            self.channel_pivot_changed.emit()
            return
        sess = session_store.load_session()
        target = sess.last_room_id if sess and st.find_channel(sess.last_room_id) else self.channel_view.first_channel_id()
        if target:
            self.open_channel(target)
        else:
            self.channel_pivot_changed.emit()

    def _on_channel_pivot(self, room_id: str) -> None:
        if room_id == self.current_room:
            self.channel_pivot_changed.emit()

    def _on_roles(self, roles: RoleSet) -> None:
        self.roles = roles
        self.renderer.set_roles(roles)
        self.chat_area.refresh_all()
        self._update_candidates()

    def _on_members(self, room_id: str, members: list[MemberInfo]) -> None:
        self._members[room_id] = members
        if room_id == self.current_room or (self.structure and room_id == self.structure.space_id):
            self._update_candidates()
        if self._open_roles_when_ready and self.structure and room_id == self.structure.space_id:
            self._open_roles_when_ready = False
            self._manage_roles()

    def _update_candidates(self) -> None:
        merged: dict[str, MemberInfo] = {}
        if self.structure:
            for m in self._members.get(self.structure.space_id, []):
                merged[m.user_id] = m
        for m in self._members.get(self.current_room or "", []):
            merged[m.user_id] = m
        self.type_bar.set_candidates(sorted(merged.values(), key=lambda m: m.display_name.lower()), self.roles)

    def _on_unread(self, room_id: str, count: int, highlight: int) -> None:
        if room_id == self.current_room:
            if count:
                self._read_timer.start()
            return
        self.channel_view.set_unread(room_id, count, highlight)

    def _on_history(self, room_id: str, events: list, reached: bool) -> None:
        self.store.ingest(room_id, events, live=False)
        self.store.set_reached_start(room_id, reached)
        self.store.set_history_loading(room_id, False)
        # 表示できるメッセージが少なければもう 1 ページ読む
        if room_id == self.current_room and not reached and self.store.server_message_count(room_id) < 20:
            QTimer.singleShot(0, self, lambda: self.request_history(room_id))

    def _on_history_failed(self, room_id: str, err: str) -> None:
        self.store.set_history_loading(room_id, False)
        self.override.post_system(f"過去のメッセージを読み込めませんでした: {err}", room_id, level="error")

    def _on_live_message(self, room_id: str, msg: ChatMessage) -> None:
        if room_id == self.current_room and self.isActiveWindow() and self.chat_area.is_near_bottom():
            self._read_timer.start()

    def _on_error(self, text: str) -> None:
        if self.current_room:
            self.override.post_system(text, level="error")
        else:
            QMessageBox.warning(self.chat_pane, "エラー", text)

    def _on_status(self, text: str) -> None:
        self.status_banner.setText(text)
        self.status_banner.setVisible(bool(text))

    def _on_download_finished(self, path: str, err: str) -> None:
        if err:
            self.override.post_system(f"ダウンロードに失敗しました: {err}", level="error")
        else:
            self.override.post_system(f"保存しました: {path}", level="success")

    # ==================================================================
    # チャンネル操作
    # ==================================================================
    def open_channel(self, room_id: str) -> None:
        if self.structure is None:
            return
        ch = self.structure.find_channel(room_id)
        if ch is None:
            return
        self.current_room = room_id
        self.channel_view.set_current(room_id)
        self.channel_header.set_channel(ch.name, ch.topic, ch.encrypted)
        self.chat_area.set_room(room_id, ch.name, ch.topic)
        encrypted = ch.encrypted or self.backend.room_is_encrypted(room_id)
        self.type_bar.set_channel(ch.name, not encrypted,
                                  "🔒 暗号化されたチャンネルには送信できません (このクライアントは E2EE 非対応)")
        self._update_candidates()
        self.backend.fetch_members(room_id)
        if self.store.server_message_count(room_id) < 30:
            self.request_history(room_id)
        self._read_timer.start()
        session_store.update_session(last_room_id=room_id)
        self.type_bar.focus_input()
        self.channel_pivot_changed.emit()

    def _current_channel(self) -> ChannelInfo | None:
        if self.structure is None or not self.current_room:
            return None
        return self.structure.find_channel(self.current_room)

    def current_channel_pivot(self) -> str:
        ch = self._current_channel()
        return ch.channel_pivot if ch else ""

    def chat_history(self) -> dict[str, dict]:
        """読み込み済みのメッセージをチャンネルごとの dict にする (呼ぶたびに新しいコピー)。"""
        st = self.backend.structure
        if st is None:
            return {}
        return {ch.room_id: self._channel_dict(ch, self.store.messages(ch.room_id))
                for ch in st.all_channels()}

    def find_channel(self, channel: str) -> ChannelInfo | None:
        """ルーム ID か channel_pivot でチャンネルを探す (重複時は一覧の最も上)。"""
        st = self.backend.structure
        if st is None or not channel:
            return None
        return next((c for c in st.all_channels() if channel in (c.room_id, c.channel_pivot)), None)

    def range_history(self, ch: ChannelInfo, events: list, since_ms: int, until_ms: float) -> dict:
        """取得したイベントから、期間内のメッセージを持つ dict を作る (画面の表示には影響しない)。"""
        store = TimelineStore()
        store.ingest(ch.room_id, events, live=False)
        messages = [m for m in store.messages(ch.room_id) if since_ms <= m.timestamp <= until_ms]
        return {"room_id": ch.room_id, **self._channel_dict(ch, messages)}

    def _channel_dict(self, ch: ChannelInfo, messages: list[ChatMessage]) -> dict:
        st = self.backend.structure
        categories = {c.room_id: c.name for c in st.categories} if st else {}
        return {
            "name": ch.name,
            "category": categories.get(ch.category_id),
            "channel_pivot": ch.channel_pivot,
            # このクライアントだけの表示と、送信中・送信失敗のものは履歴に含めない
            "messages": [_message_dict(m) for m in messages
                         if not m.is_local and m.send_state == SendState.SENT],
        }

    def set_channel_pivot(self, value: str) -> bool:
        ch = self._current_channel()
        if ch is None:
            return False
        self.backend.set_channel_pivot(ch.room_id, value)
        return True

    def open_channel_pivot(self, value: str) -> bool:
        if value and self.current_channel_pivot() == value:
            return True     # 既に開いている
        ch = self.structure.find_channel_by_pivot(value) if self.structure else None
        if ch is None:
            return False
        self.open_channel(ch.room_id)
        return True

    def request_history(self, room_id: str) -> None:
        tl = self.store.room(room_id)
        if tl.history_loading or tl.reached_start:
            return
        self.store.set_history_loading(room_id, True)
        self.backend.load_history(room_id)

    def _send_read_marker(self) -> None:
        if not self.current_room:
            return
        eid = self.store.last_server_event_id(self.current_room)
        if eid:
            self.backend.mark_read(self.current_room, eid)
        self.channel_view.set_unread(self.current_room, 0, 0)

    def _create_channel(self, category_id: str | None) -> None:
        if self.structure is None:
            return
        dlg = CreateChannelDialog(self.structure, category_id, self.chat_pane)
        if dlg.exec():
            name, topic, cat, pivot = dlg.values()
            self.backend.create_channel(name, topic, cat, pivot)
            self.override.post_system(f"チャンネル #{name} を作成しています…")

    def _create_category(self) -> None:
        dlg = CreateCategoryDialog(self.chat_pane)
        if dlg.exec():
            self.backend.create_category(dlg.value())

    def _bulk_create(self) -> None:
        if self.structure is None:
            return
        dlg = BulkCreateDialog(self.structure, self.chat_pane)
        if dlg.exec() and dlg.values():
            self.backend.create_channels(dlg.values())

    def _on_bulk_finished(self, done: int, total: int, error: str) -> None:
        if error:
            self._on_error(f"一括作成を途中で止めました ({done} / {total} 件作成済み)。{error}")
        elif self.current_room:
            text = f"{done} 件のチャンネルを作成しました。" if done == total \
                else f"一括作成を中止しました ({done} / {total} 件作成済み)。"
            self.override.post_system(text, level="success" if done == total else "warning")

    def _edit_pivot(self, room_id: str) -> None:
        ch = self.structure.find_channel(room_id) if self.structure else None
        if ch is None:
            return
        before = ch.channel_pivot
        dlg = ChannelPivotDialog(ch.name, before, self.chat_pane)
        if dlg.exec() and dlg.value() != before:
            self.backend.set_channel_pivot(room_id, dlg.value())

    def _manage_roles(self) -> None:
        if self.structure is None:
            return
        members = self._members.get(self.structure.space_id)
        if members is None:
            self._open_roles_when_ready = True
            self.backend.fetch_members(self.structure.space_id)
            return
        dlg = RoleManagerDialog(self.roles, members, self.backend.user_id, self.chat_pane)
        if dlg.exec():
            self.backend.save_roles(dlg.result_roles())

    def _logout(self) -> None:
        if QMessageBox.question(self.chat_pane, "ログアウト", "ログアウトしますか？") == QMessageBox.Yes:
            self.backend.logout()

    # ==================================================================
    # メッセージ操作
    # ==================================================================
    def _on_send(self, text: str, mentions: list, reply_to, mention_reply: bool, files: list) -> None:
        if not self.current_room:
            return
        self.chat_area.set_replying(None)
        self.send_handler.send(self.current_room, text, mentions, reply_to, mention_reply, files)

    def _start_reply(self, msg: ChatMessage) -> None:
        self.type_bar.start_reply(msg)
        self.chat_area.set_replying(msg)

    def toggle_reaction(self, msg: ChatMessage, key: str) -> None:
        if msg.is_local or msg.send_state != SendState.SENT:
            return
        mine = msg.reactions.get(key, {}).get(self.backend.user_id)
        if mine and not mine.startswith("local."):
            self.backend.redact(msg.room_id, mine)
        else:
            self.backend.send_reaction(msg.room_id, msg.event_id, key)

    def _open_reaction_picker(self, msg: ChatMessage, pos: QPoint) -> None:
        picker = EmojiPicker(self.chat_pane)
        picker.emoji_selected.connect(lambda e: self.toggle_reaction(msg, e))
        picker.popup_at(pos)

    def _delete_message(self, msg: ChatMessage) -> None:
        if msg.is_local or msg.send_state == SendState.FAILED:
            self._discard(msg)
            return
        preview = html.escape((msg.body or (msg.attachments[0].name if msg.attachments else ""))[:200])
        box = QMessageBox(QMessageBox.Warning, "メッセージを削除",
                          f"本当にこのメッセージを削除しますか？<br><br><i>{preview}</i>",
                          QMessageBox.Yes | QMessageBox.Cancel, self.chat_pane)
        box.setTextFormat(Qt.RichText)
        if box.exec() == QMessageBox.Yes:
            self.backend.redact(msg.room_id, msg.event_id)

    def _discard(self, msg: ChatMessage) -> None:
        if msg.send_state == SendState.FAILED:
            self.send_handler.discard_failed(msg)
        elif self.override.is_override(msg):
            self.override.remove(msg)
        else:
            self.store.remove(msg.room_id, msg.key)

    def _download(self, msg: ChatMessage, att: Attachment) -> None:
        if not att.mxc_url:
            return
        path, _ = QFileDialog.getSaveFileName(self.chat_pane, "ファイルを保存", att.name)
        if path:
            self.backend.download_to(att.mxc_url, path)

    def _on_user_clicked(self, user_id: str) -> None:
        if user_id.endswith(":local"):
            return
        name = self.backend.name_of(user_id)
        menu = QMenu(self.chat_pane)
        title = menu.addAction(f"{name}  ({user_id})")
        title.setEnabled(False)
        roles = self.roles.roles_of(user_id)
        if roles:
            r = menu.addAction("ロール: " + "、".join(x.name for x in roles))
            r.setEnabled(False)
        menu.addSeparator()
        menu.addAction("メンションする",
                       lambda: self.type_bar.insert_mention(MentionTarget("user", user_id, name)))
        menu.addAction("ユーザー ID をコピー", lambda: QApplication.clipboard().setText(user_id))
        menu.exec(QCursor.pos())

    # ==================================================================
    # 終了
    # ==================================================================
    def closeEvent(self, ev):
        self._read_timer.stop()
        super().closeEvent(ev)
