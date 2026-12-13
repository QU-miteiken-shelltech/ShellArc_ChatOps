"""チャンネルごとのメッセージを保持するメモリ上のストア (UI スレッドで動作)。

バックエンドから届いたイベント (メッセージ・リアクション・削除・編集) と、
ローカルエコー (送信中メッセージ)、ChatOpChatOverride のフェイクメッセージを
1 本のタイムラインにまとめ、変化を Qt シグナルで ChatArea に通知します。
"""

from __future__ import annotations

import bisect
from dataclasses import dataclass, field

from PySide6.QtCore import QObject, Signal

from .models import (
    ChatMessage, EditEvent, ParsedEvent, ReactionEvent, RedactionEvent, SendState,
)


@dataclass
class RoomTimeline:
    messages: list[ChatMessage] = field(default_factory=list)       # timestamp 昇順
    by_id: dict[str, ChatMessage] = field(default_factory=dict)
    by_txn: dict[str, ChatMessage] = field(default_factory=dict)
    # reaction_event_id -> (target_id, key, sender)
    reaction_index: dict[str, tuple[str, str, str]] = field(default_factory=dict)
    pending_reactions: dict[str, list[ReactionEvent]] = field(default_factory=dict)
    pending_edits: dict[str, list[EditEvent]] = field(default_factory=dict)
    reached_start: bool = False
    history_loading: bool = False


class TimelineStore(QObject):
    message_added = Signal(str, object, int)    # room_id, ChatMessage, index
    message_updated = Signal(str, object)       # room_id, ChatMessage
    message_removed = Signal(str, str)          # room_id, key
    history_state_changed = Signal(str)         # room_id (loading / reached_start 変化)
    reply_target_needed = Signal(str, str)      # room_id, event_id
    live_message = Signal(str, object)          # room_id, ChatMessage (新着のみ)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._rooms: dict[str, RoomTimeline] = {}
        self._requested_replies: set[tuple[str, str]] = set()
        # 個別取得した返信先 (None = 取得できなかった)
        self._fetched_replies: dict[tuple[str, str], ChatMessage | None] = {}

    # ------------------------------------------------------------------ 参照
    def room(self, room_id: str) -> RoomTimeline:
        tl = self._rooms.get(room_id)
        if tl is None:
            tl = self._rooms[room_id] = RoomTimeline()
        return tl

    def messages(self, room_id: str) -> list[ChatMessage]:
        return list(self.room(room_id).messages)

    def get(self, room_id: str, key: str) -> ChatMessage | None:
        return self.room(room_id).by_id.get(key)

    def server_message_count(self, room_id: str) -> int:
        return sum(1 for m in self.room(room_id).messages if not m.is_local)

    def last_server_event_id(self, room_id: str) -> str | None:
        for m in reversed(self.room(room_id).messages):
            if not m.is_local and m.send_state == SendState.SENT and m.event_id.startswith("$"):
                return m.event_id
        return None

    def set_history_loading(self, room_id: str, loading: bool) -> None:
        self.room(room_id).history_loading = loading
        self.history_state_changed.emit(room_id)

    def set_reached_start(self, room_id: str, reached: bool) -> None:
        self.room(room_id).reached_start = reached
        self.history_state_changed.emit(room_id)

    # ------------------------------------------------------------------ 取り込み
    def ingest(self, room_id: str, events: list[ParsedEvent], live: bool) -> None:
        for ev in events:
            if isinstance(ev, ChatMessage):
                self._add_message(room_id, ev, live)
            elif isinstance(ev, ReactionEvent):
                self.apply_reaction(ev)
            elif isinstance(ev, RedactionEvent):
                self._apply_redaction(ev)
            elif isinstance(ev, EditEvent):
                self._apply_edit(ev)

    def _insert(self, tl: RoomTimeline, msg: ChatMessage) -> int:
        keys = [m.timestamp for m in tl.messages]
        idx = bisect.bisect_right(keys, msg.timestamp)
        tl.messages.insert(idx, msg)
        tl.by_id[msg.key] = msg
        return idx

    def _add_message(self, room_id: str, msg: ChatMessage, live: bool) -> None:
        tl = self.room(room_id)
        if msg.event_id in tl.by_id:
            return
        # 自分が送ったメッセージがサーバーから戻ってきた → ローカルエコーを置き換え
        if msg.txn_id and msg.txn_id in tl.by_txn:
            echo = tl.by_txn.pop(msg.txn_id)
            self._replace(tl, echo, msg)
            self.message_updated.emit(room_id, echo)
            return
        self._resolve_reply(room_id, msg)
        idx = self._insert(tl, msg)
        self._apply_pending(room_id, msg)
        self.message_added.emit(room_id, msg, idx)
        self._refresh_replies_to(room_id, msg)
        if live:
            self.live_message.emit(room_id, msg)

    def _replace(self, tl: RoomTimeline, old: ChatMessage, new: ChatMessage) -> None:
        """old の位置を保ったまま中身を new に差し替える (ウィジェットは key で引くので old.key を維持)。"""
        old_key = old.key
        new.reactions = old.reactions or new.reactions
        self._resolve_reply(new.room_id, new)
        # ChatArea は key でウィジェットを管理するため、event_id をウィジェットキーとして
        # 引き継げるよう old オブジェクト自体を更新する
        for f in ("event_id", "sender_name", "body", "formatted_body", "timestamp", "msgtype",
                  "attachments", "reply_to", "mentioned_user_ids", "mentions_room",
                  "role_mentions", "encrypted"):
            setattr(old, f, getattr(new, f))
        old.send_state = SendState.SENT
        old.send_error = ""
        tl.by_id.pop(old_key, None)
        tl.by_id[old.event_id] = old
        old._widget_key = old_key  # type: ignore[attr-defined]
        self._apply_pending(new.room_id, old)

    # ---- ローカルエコー ----
    def add_local_echo(self, msg: ChatMessage) -> None:
        tl = self.room(msg.room_id)
        msg.send_state = SendState.PENDING
        if msg.txn_id:
            tl.by_txn[msg.txn_id] = msg
        self._resolve_reply(msg.room_id, msg)
        idx = self._insert(tl, msg)
        self.message_added.emit(msg.room_id, msg, idx)

    def confirm_echo(self, room_id: str, txn_id: str, event_id: str) -> None:
        tl = self.room(room_id)
        echo = tl.by_txn.get(txn_id)
        if echo is None:
            return
        if event_id in tl.by_id and tl.by_id[event_id] is not echo:
            # sync の方が先に届いていた → エコーを消す
            tl.by_txn.pop(txn_id, None)
            self.remove(room_id, echo.key)
            return
        old_key = echo.key
        tl.by_id.pop(old_key, None)
        echo.event_id = event_id
        echo._widget_key = getattr(echo, "_widget_key", old_key)  # type: ignore[attr-defined]
        echo.send_state = SendState.SENT
        tl.by_id[event_id] = echo
        tl.by_txn.pop(txn_id, None)
        self._apply_pending(room_id, echo)
        self.message_updated.emit(room_id, echo)

    def fail_echo(self, room_id: str, txn_id: str, error: str) -> None:
        echo = self.room(room_id).by_txn.get(txn_id)
        if echo is None:
            return
        echo.send_state = SendState.FAILED
        echo.send_error = error
        self.message_updated.emit(room_id, echo)

    def retry_echo(self, room_id: str, txn_id: str) -> None:
        echo = self.room(room_id).by_txn.get(txn_id)
        if echo is not None:
            echo.send_state = SendState.PENDING
            echo.send_error = ""
            self.message_updated.emit(room_id, echo)

    # ---- ローカル専用 (フェイク) ----
    def add_local(self, msg: ChatMessage) -> None:
        msg.is_local = True
        tl = self.room(msg.room_id)
        idx = self._insert(tl, msg)
        self.message_added.emit(msg.room_id, msg, idx)

    def update(self, room_id: str, msg: ChatMessage) -> None:
        self.message_updated.emit(room_id, msg)

    def remove(self, room_id: str, key: str) -> None:
        tl = self.room(room_id)
        msg = tl.by_id.pop(key, None)
        if msg is None:
            return
        try:
            tl.messages.remove(msg)
        except ValueError:
            pass
        if msg.txn_id:
            tl.by_txn.pop(msg.txn_id, None)
        self.message_removed.emit(room_id, widget_key(msg))

    # ---- リアクション ----
    def apply_reaction(self, r: ReactionEvent) -> None:
        tl = self.room(r.room_id)
        if r.event_id in tl.reaction_index:
            return
        target = tl.by_id.get(r.target_id)
        if target is None:
            tl.pending_reactions.setdefault(r.target_id, []).append(r)
            return
        tl.reaction_index[r.event_id] = (r.target_id, r.key, r.sender)
        target.reactions.setdefault(r.key, {})[r.sender] = r.event_id
        self.message_updated.emit(r.room_id, target)

    def _apply_redaction(self, ev: RedactionEvent) -> None:
        tl = self.room(ev.room_id)
        if ev.redacts in tl.reaction_index:
            target_id, key, sender = tl.reaction_index.pop(ev.redacts)
            target = tl.by_id.get(target_id)
            if target is not None:
                senders = target.reactions.get(key, {})
                if senders.get(sender) == ev.redacts:
                    senders.pop(sender, None)
                if not senders:
                    target.reactions.pop(key, None)
                self.message_updated.emit(ev.room_id, target)
            return
        # 未取り込みのリアクションの削除
        for tid, lst in tl.pending_reactions.items():
            tl.pending_reactions[tid] = [r for r in lst if r.event_id != ev.redacts]
        if ev.redacts in tl.by_id:
            self.remove(ev.room_id, ev.redacts)

    # ---- 編集 ----
    def _apply_edit(self, ev: EditEvent) -> None:
        tl = self.room(ev.room_id)
        target = tl.by_id.get(ev.target_id)
        if target is None:
            tl.pending_edits.setdefault(ev.target_id, []).append(ev)
            return
        if target.sender != ev.sender:
            return  # 他人による編集は無効 (仕様)
        target.body = ev.new_body
        target.formatted_body = ev.new_formatted_body
        target.edited = True
        self.message_updated.emit(ev.room_id, target)

    def _apply_pending(self, room_id: str, msg: ChatMessage) -> None:
        tl = self.room(room_id)
        for r in tl.pending_reactions.pop(msg.event_id, []):
            self.apply_reaction(r)
        for e in sorted(tl.pending_edits.pop(msg.event_id, []), key=lambda e: e.timestamp):
            self._apply_edit(e)

    # ---- 返信プレビュー ----
    def _resolve_reply(self, room_id: str, msg: ChatMessage) -> None:
        if msg.reply_to is None or msg.reply_to.resolved:
            return
        target = self.room(room_id).by_id.get(msg.reply_to.event_id)
        if target is not None:
            self._fill_reply(msg, target)
        elif (room_id, msg.reply_to.event_id) in self._fetched_replies:
            self._apply_fetched(msg, self._fetched_replies[(room_id, msg.reply_to.event_id)])
        elif (room_id, msg.reply_to.event_id) not in self._requested_replies:
            self._requested_replies.add((room_id, msg.reply_to.event_id))
            self.reply_target_needed.emit(room_id, msg.reply_to.event_id)

    @staticmethod
    def _fill_reply(msg: ChatMessage, target: ChatMessage) -> None:
        assert msg.reply_to is not None
        msg.reply_to.sender = target.sender
        msg.reply_to.sender_name = target.sender_name
        msg.reply_to.preview = target.body or (
            f"📎 {target.attachments[0].name}" if target.attachments else "")
        msg.reply_to.resolved = True

    def _apply_fetched(self, msg: ChatMessage, target: ChatMessage | None) -> None:
        assert msg.reply_to is not None
        if target is None:
            msg.reply_to.preview = "元のメッセージは削除されたか、読み込めませんでした"
            msg.reply_to.resolved = True
        else:
            self._fill_reply(msg, target)

    def _refresh_replies_to(self, room_id: str, target: ChatMessage) -> None:
        for m in self.room(room_id).messages:
            if m.reply_to and not m.reply_to.resolved and m.reply_to.event_id == target.event_id:
                self._fill_reply(m, target)
                self.message_updated.emit(room_id, m)

    def provide_reply_target(self, room_id: str, target: ChatMessage | None, event_id: str) -> None:
        """バックエンドで個別取得した返信先イベントを反映する。"""
        self._fetched_replies[(room_id, event_id)] = target
        for m in self.room(room_id).messages:
            if m.reply_to and not m.reply_to.resolved and m.reply_to.event_id == event_id:
                self._apply_fetched(m, target)
                self.message_updated.emit(room_id, m)


def widget_key(msg: ChatMessage) -> str:
    """ChatArea がウィジェットを引くためのキー (エコー確定後も最初のキーを維持)。"""
    return getattr(msg, "_widget_key", None) or msg.key
