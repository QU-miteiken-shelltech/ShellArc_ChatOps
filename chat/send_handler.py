"""ChatOpSendHandler : 送信ボタン (Enter) が押されてからの処理。

処理の流れ:
    1. OutgoingMessage を組み立てる
    2. pre_send_hooks を順に実行 (内容の書き換え / None を返すと送信中止)
    3. テキスト: Markdown・メンション・返信を含む content を作成
       ファイル: 1 ファイル = 1 イベント (Matrix の仕様) としてアップロード → 送信
    4. ローカルエコー (送信中表示) をタイムラインに即時追加
    5. バックエンドに送信を依頼
    6. 結果を受けてエコーを「送信済み」or「失敗」に更新
       失敗時は ChatOpChatOverride で「あなただけに表示」のエラーメッセージを出す
    7. post_send_hooks を実行 (成功・失敗どちらでも)
失敗したメッセージは retry() で再送できます (MessageWidget の「再送信」リンク)。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QImageReader

from .chat_override import ChatOpChatOverride
from .matrix_backend import MatrixBackend
from .mention import build_text_content
from .models import (
    Attachment, ChatMessage, MentionTarget, ReplyInfo, RoleSet, SendState, new_txn_id,
)
from .timeline_store import TimelineStore


@dataclass
class OutgoingMessage:
    room_id: str
    text: str
    mentions: list[MentionTarget] = field(default_factory=list)
    reply_to: ChatMessage | None = None
    mention_reply_author: bool = True
    files: list[str] = field(default_factory=list)


@dataclass
class _Pending:
    room_id: str
    kind: str                 # "text" | "file"
    content: dict | None = None
    path: str | None = None
    size: tuple[int | None, int | None] = (None, None)
    reply_to: ChatMessage | None = None
    outgoing: OutgoingMessage | None = None


PreSendHook = Callable[[OutgoingMessage], "OutgoingMessage | None"]
PostSendHook = Callable[[OutgoingMessage, ChatMessage, bool], None]   # (送信内容, エコー, 成功?)


class ChatOpSendHandler(QObject):
    sent = Signal(str, str)        # room_id, event_id
    failed = Signal(str, str)      # room_id, error

    def __init__(self, backend: MatrixBackend, store: TimelineStore, override: ChatOpChatOverride,
                 roles_provider: Callable[[], RoleSet], parent=None):
        super().__init__(parent)
        self.backend = backend
        self.store = store
        self.override = override
        self._roles = roles_provider
        self.pre_send_hooks: list[PreSendHook] = []
        self.post_send_hooks: list[PostSendHook] = []
        self._pending: dict[str, _Pending] = {}
        self._echo: dict[str, ChatMessage] = {}
        backend.send_result.connect(self._on_result)

    # ------------------------------------------------------------------ 入口
    def send(self, room_id: str, text: str, mentions: list[MentionTarget] | None = None,
             reply_to: ChatMessage | None = None, mention_reply_author: bool = True,
             files: list[str] | None = None) -> None:
        out = OutgoingMessage(room_id, text.strip(), list(mentions or []), reply_to,
                              mention_reply_author, list(files or []))
        for hook in self.pre_send_hooks:
            res = hook(out)
            if res is None:
                return  # フックが送信を中止
            out = res
        if not out.text and not out.files:
            return
        if self.backend.room_is_encrypted(out.room_id):
            self.override.post_system("このチャンネルは暗号化されているため、このクライアントからは送信できません。",
                                      out.room_id, level="error")
            return

        # 返信は最初に送るイベントだけに付ける
        file_reply = out.reply_to
        if out.text:
            self._send_text(out, out.reply_to)
            file_reply = None
        for i, path in enumerate(out.files):
            self._send_file(out, path, file_reply if i == 0 else None)

    # ------------------------------------------------------------------ テキスト
    def _send_text(self, out: OutgoingMessage, reply_to: ChatMessage | None) -> None:
        me = self.backend.user_id
        content = build_text_content(out.text, out.mentions, self._roles(), me,
                                     reply_to, out.mention_reply_author)
        txn = new_txn_id()
        echo = ChatMessage(
            room_id=out.room_id, event_id=txn, sender=me, sender_name=self.backend.name_of(me),
            body=out.text, formatted_body=content.get("formatted_body"), txn_id=txn,
            mentioned_user_ids=set(content.get("m.mentions", {}).get("user_ids", [])),
            mentions_room=bool(content.get("m.mentions", {}).get("room")),
        )
        if reply_to is not None:
            echo.reply_to = self._reply_info(reply_to)
        self._pending[txn] = _Pending(out.room_id, "text", content=content, outgoing=out)
        self._echo[txn] = echo
        self.store.add_local_echo(echo)
        self.backend.send_message(out.room_id, content, txn)

    # ------------------------------------------------------------------ ファイル
    def _send_file(self, out: OutgoingMessage, path: str, reply_to: ChatMessage | None) -> None:
        p = Path(path)
        if not p.is_file():
            self.override.post_system(f"ファイルが見つかりません: {path}", out.room_id, level="error")
            return
        me = self.backend.user_id
        reader = QImageReader(str(p))
        w = h = None
        mime = "application/octet-stream"
        if reader.canRead():
            sz = reader.size()
            w, h = (sz.width(), sz.height()) if sz.isValid() else (None, None)
            fmt = bytes(reader.format()).decode() or "png"
            mime = f"image/{'jpeg' if fmt == 'jpg' else fmt}"
        else:
            import mimetypes
            mime = mimetypes.guess_type(p.name)[0] or mime
        txn = new_txn_id()
        echo = ChatMessage(
            room_id=out.room_id, event_id=txn, sender=me, sender_name=self.backend.name_of(me),
            body="", msgtype="m.image" if mime.startswith("image/") else "m.file", txn_id=txn,
            attachments=[Attachment(name=p.name, mimetype=mime, size=p.stat().st_size,
                                    width=w, height=h, local_path=str(p))],
        )
        if reply_to is not None:
            echo.reply_to = self._reply_info(reply_to)
        self._pending[txn] = _Pending(out.room_id, "file", path=str(p), size=(w, h),
                                      reply_to=reply_to, outgoing=out)
        self._echo[txn] = echo
        self.store.add_local_echo(echo)
        self.backend.upload_and_send(out.room_id, str(p), txn, w, h, reply_to)

    @staticmethod
    def _reply_info(target: ChatMessage) -> ReplyInfo:
        return ReplyInfo(event_id=target.event_id, sender=target.sender,
                         sender_name=target.sender_name,
                         preview=target.body or (f"📎 {target.attachments[0].name}" if target.attachments else ""),
                         resolved=True)

    # ------------------------------------------------------------------ 結果
    def _on_result(self, room_id: str, txn_id: str, event_id: str, error: str) -> None:
        pend = self._pending.get(txn_id)
        if pend is None:
            return  # このハンドラ経由ではない送信
        echo = self._echo.get(txn_id)
        if error:
            self.store.fail_echo(room_id, txn_id, error)
            self.override.post_system(f"メッセージを送信できませんでした: {error}", room_id, level="error")
            self.failed.emit(room_id, error)
            ok = False
        else:
            self.store.confirm_echo(room_id, txn_id, event_id)
            self._pending.pop(txn_id, None)
            self._echo.pop(txn_id, None)
            self.sent.emit(room_id, event_id)
            ok = True
        if pend.outgoing is not None and echo is not None:
            for hook in self.post_send_hooks:
                try:
                    hook(pend.outgoing, echo, ok)
                except Exception as e:  # noqa: BLE001
                    print("post_send_hook error:", e)

    def retry(self, msg: ChatMessage) -> None:
        txn = msg.txn_id
        if not txn or txn not in self._pending:
            return
        pend = self._pending[txn]
        echo = self._echo.get(txn)
        if echo is not None and echo.send_state != SendState.FAILED:
            return
        self.store.retry_echo(pend.room_id, txn)
        if pend.kind == "text" and pend.content is not None:
            self.backend.send_message(pend.room_id, pend.content, txn)
        elif pend.kind == "file" and pend.path:
            self.backend.upload_and_send(pend.room_id, pend.path, txn, pend.size[0], pend.size[1],
                                         pend.reply_to)

    def discard_failed(self, msg: ChatMessage) -> None:
        if msg.txn_id:
            self._pending.pop(msg.txn_id, None)
            self._echo.pop(msg.txn_id, None)
        self.store.remove(msg.room_id, msg.key)
