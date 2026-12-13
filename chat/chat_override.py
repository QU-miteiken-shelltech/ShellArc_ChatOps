"""ChatOpChatOverride : サーバーを通さない「ローカル専用のフェイクメッセージ」。

Matrix サーバーには何も送信せず、このクライアントの UI 上だけに
あたかもメッセージのように表示されるメッセージを作成・編集・削除できます。
(Discord の「あなただけに表示されています」メッセージに相当)

使い方の例:
    ui.override.post_system("ようこそ！これはローカル表示です")
    msg = ui.override.post("ビルド中…", author="CI Bot", tag="BOT")
    ui.override.edit(msg, "ビルド完了 ✅")
    ui.override.post_as("@alice:matrix.org", "Alice", "本人が送ったように見えるテキスト")
    ui.override.remove(msg)

room_id を省略すると現在開いているチャンネルに表示されます。
ここで作ったメッセージはメモリ上のみで、アプリを終了すると消えます。
"""

from __future__ import annotations

import time
from typing import Any, Callable

from PySide6.QtCore import QObject, Signal

from .models import Attachment, ChatMessage, ReplyInfo, new_local_id
from .timeline_store import TimelineStore

LEVEL_COLORS = {
    "info": "#5865f2",
    "success": "#23a55a",
    "warning": "#f0b232",
    "error": "#f23f43",
}


class ChatOpChatOverride(QObject):
    posted = Signal(object)          # ChatMessage
    edited = Signal(object)          # ChatMessage
    removed = Signal(str, str)       # room_id, local_id

    def __init__(self, store: TimelineStore, current_room: Callable[[], str | None] | None = None,
                 parent=None):
        super().__init__(parent)
        self.store = store
        self._current_room = current_room or (lambda: None)
        self._messages: dict[str, ChatMessage] = {}

    def set_current_room_provider(self, fn: Callable[[], str | None]) -> None:
        self._current_room = fn

    # ------------------------------------------------------------------ 作成
    def post(
        self,
        text: str,
        room_id: str | None = None,
        *,
        author: str = "ChatOps",
        author_id: str = "@chatops:local",
        tag: str | None = "SYSTEM",
        note: str | None = "あなただけに表示されています",
        accent_color: str | None = None,
        formatted_html: str | None = None,
        attachments: list[Attachment] | None = None,
        reply_to: ChatMessage | None = None,
        mention_me: bool = False,
        timestamp: int | None = None,
    ) -> ChatMessage | None:
        """フェイクメッセージを表示して、その ChatMessage を返す。"""
        rid = room_id or self._current_room()
        if not rid:
            return None
        msg = ChatMessage(
            room_id=rid, event_id=new_local_id(), sender=author_id, sender_name=author,
            body=text, formatted_body=formatted_html,
            timestamp=timestamp if timestamp is not None else int(time.time() * 1000),
            attachments=list(attachments or []),
            is_local=True, local_note=note, author_tag=tag, accent_color=accent_color,
        )
        if reply_to is not None:
            msg.reply_to = ReplyInfo(event_id=reply_to.event_id, sender=reply_to.sender,
                                     sender_name=reply_to.sender_name, preview=reply_to.body,
                                     resolved=True)
        if mention_me:
            msg.mentions_room = True
        self._messages[msg.event_id] = msg
        self.store.add_local(msg)
        self.posted.emit(msg)
        return msg

    def post_system(self, text: str, room_id: str | None = None, level: str = "info") -> ChatMessage | None:
        icon = {"info": "ℹ️", "success": "✅", "warning": "⚠️", "error": "⛔"}.get(level, "")
        return self.post(f"{icon} {text}".strip(), room_id, author="ChatOps", tag="SYSTEM",
                         accent_color=LEVEL_COLORS.get(level))

    def post_as(self, sender_id: str, sender_name: str, text: str, room_id: str | None = None,
                **kwargs) -> ChatMessage | None:
        """実在ユーザーが送ったように見えるフェイク (タグ・注記なし)。ローカル表示のみ。"""
        kwargs.setdefault("tag", None)
        kwargs.setdefault("note", None)
        return self.post(text, room_id, author=sender_name, author_id=sender_id, **kwargs)

    # ------------------------------------------------------------------ 変更
    def _resolve(self, msg_or_id: ChatMessage | str) -> ChatMessage | None:
        if isinstance(msg_or_id, ChatMessage):
            return self._messages.get(msg_or_id.event_id)
        return self._messages.get(msg_or_id)

    def edit(self, msg_or_id: ChatMessage | str, text: str | None = None, *,
             formatted_html: str | None = None, note: Any = ..., tag: Any = ...,
             accent_color: Any = ...) -> None:
        """テキストや注記を変更する (引数を省略した項目はそのまま)。"""
        msg = self._resolve(msg_or_id)
        if msg is None:
            return
        if text is not None:
            msg.body = text
            msg.formatted_body = formatted_html
        if note is not ...:
            msg.local_note = note
        if tag is not ...:
            msg.author_tag = tag
        if accent_color is not ...:
            msg.accent_color = accent_color
        self.store.update(msg.room_id, msg)
        self.edited.emit(msg)

    def add_reaction(self, msg_or_id: ChatMessage | str, key: str, sender: str = "@chatops:local") -> None:
        msg = self._resolve(msg_or_id)
        if msg is None:
            return
        msg.reactions.setdefault(key, {})[sender] = new_local_id()
        self.store.update(msg.room_id, msg)

    def remove(self, msg_or_id: ChatMessage | str) -> None:
        msg = self._resolve(msg_or_id)
        if msg is None:
            return
        self._messages.pop(msg.event_id, None)
        self.store.remove(msg.room_id, msg.event_id)
        self.removed.emit(msg.room_id, msg.event_id)

    def clear(self, room_id: str | None = None) -> None:
        for msg in list(self._messages.values()):
            if room_id is None or msg.room_id == room_id:
                self.remove(msg)

    # ------------------------------------------------------------------ 参照
    def messages(self, room_id: str | None = None) -> list[ChatMessage]:
        return [m for m in self._messages.values() if room_id is None or m.room_id == room_id]

    def is_override(self, msg: ChatMessage) -> bool:
        return msg.event_id in self._messages
