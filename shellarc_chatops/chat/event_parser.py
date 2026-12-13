"""Matrix の生イベント (dict) を models の dataclass に変換する。

nio のイベントクラスはバージョンによって差があるため、`event.source` の
生 JSON を直接解釈する方式にしています (nio のバージョン差に強くするための判断)。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Callable

from .config import ROLE_MENTIONS_KEY
from .models import (
    Attachment, ChatMessage, EditEvent, ParsedEvent, ReactionEvent,
    RedactionEvent, ReplyInfo,
)

_MX_REPLY_RE = re.compile(r"<mx-reply>.*?</mx-reply>", re.S | re.I)
_FILE_MSGTYPES = {"m.image", "m.file", "m.video", "m.audio"}


@dataclass
class ParseContext:
    my_user_id: str
    name_of: Callable[[str], str]


def _dict(value) -> dict:
    """他クライアントが送る値は型が保証されないので、dict でなければ空にする。"""
    return value if isinstance(value, dict) else {}


def _list(value) -> list:
    return value if isinstance(value, list) else []


def _size(value) -> int | None:
    """0 以上の現実的な整数だけを通す。"""
    return value if type(value) is int and 0 <= value < 2 ** 53 else None


def strip_reply_fallback(body: str) -> str:
    """旧仕様の返信フォールバック ("> <@user> 本文" の引用行) を取り除く。"""
    lines = body.split("\n")
    if not lines or not lines[0].startswith("> <"):
        return body
    i = 0
    while i < len(lines) and lines[i].startswith(">"):
        i += 1
    if i < len(lines) and lines[i] == "":
        i += 1
    return "\n".join(lines[i:])


def strip_reply_fallback_html(html_text: str) -> str:
    return _MX_REPLY_RE.sub("", html_text)


def parse_event(src: dict, room_id: str, ctx: ParseContext) -> ParsedEvent | None:
    etype = src.get("type")
    event_id = src.get("event_id", "")
    sender = src.get("sender", "")
    ts = int(src.get("origin_server_ts") or 0)
    content = _dict(src.get("content"))
    unsigned = _dict(src.get("unsigned"))
    txn_id = unsigned.get("transaction_id")

    # 削除済み (redacted) のイベントは Discord 同様に表示しない
    if "redacted_because" in unsigned:
        return None

    if etype == "m.room.message":
        if not content:
            return None
        rel = _dict(content.get("m.relates_to"))
        if rel.get("rel_type") == "m.replace" and rel.get("event_id"):
            new = _dict(content.get("m.new_content"))
            fmt = new.get("formatted_body") if new.get("format") == "org.matrix.custom.html" else None
            return EditEvent(room_id, event_id, rel["event_id"], sender,
                             str(new.get("body", content.get("body", ""))), fmt, ts)
        return _parse_message(content, room_id, event_id, sender, ts, txn_id, ctx)

    if etype == "m.room.encrypted":
        return ChatMessage(
            room_id=room_id, event_id=event_id, sender=sender,
            sender_name=ctx.name_of(sender),
            body="🔒 暗号化されたメッセージ (このクライアントは E2EE に対応していません)",
            timestamp=ts, encrypted=True, txn_id=txn_id,
        )

    if etype == "m.reaction":
        rel = _dict(content.get("m.relates_to"))
        if rel.get("rel_type") == "m.annotation" and rel.get("event_id") and rel.get("key"):
            return ReactionEvent(room_id, event_id, rel["event_id"], str(rel["key"]), sender, ts, txn_id)
        return None

    if etype == "m.room.redaction":
        redacts = src.get("redacts") or content.get("redacts")
        if redacts:
            return RedactionEvent(room_id, event_id, redacts, sender, ts)
        return None

    if etype == "m.room.member":
        membership = content.get("membership")
        prev = (unsigned.get("prev_content") or {}).get("membership")
        target = src.get("state_key", sender)
        name = content.get("displayname") or ctx.name_of(target)
        text = None
        if membership == "join" and prev != "join":
            text = f"{name} がチャンネルに参加しました。"
        elif membership == "leave" and prev == "join" and target == sender:
            text = f"{name} がチャンネルから退出しました。"
        if text:
            return ChatMessage(room_id=room_id, event_id=event_id, sender=target,
                               sender_name=name, body=text, timestamp=ts, is_system=True)
        return None

    return None


def _parse_message(content: dict, room_id: str, event_id: str, sender: str,
                   ts: int, txn_id: str | None, ctx: ParseContext) -> ChatMessage:
    msgtype = content.get("msgtype", "m.text")
    body = str(content.get("body", ""))
    fmt = content.get("formatted_body") if content.get("format") == "org.matrix.custom.html" else None
    if fmt is not None:
        fmt = str(fmt)

    # ---- 返信 ----
    reply = None
    rel = _dict(content.get("m.relates_to"))
    in_reply = _dict(rel.get("m.in_reply_to"))
    if in_reply.get("event_id"):
        reply = ReplyInfo(event_id=in_reply["event_id"])
        body = strip_reply_fallback(body)
        if fmt:
            fmt = strip_reply_fallback_html(fmt)

    # ---- 添付ファイル ----
    attachments: list[Attachment] = []
    if msgtype in _FILE_MSGTYPES:
        info = _dict(content.get("info"))
        filename = content.get("filename") or body or "file"
        url = content.get("url") or ""
        encrypted = False
        if not url and isinstance(content.get("file"), dict):
            url = content["file"].get("url", "")
            encrypted = True
        attachments.append(Attachment(
            name=str(filename), mxc_url=str(url),
            mimetype=str(info.get("mimetype") or ("image/*" if msgtype == "m.image" else "application/octet-stream")),
            size=_size(info.get("size")) or 0,
            width=_size(info.get("w")), height=_size(info.get("h")), encrypted=encrypted,
        ))
        # filename があり body と異なる場合のみ body はキャプション扱い
        if content.get("filename") and body and body != content.get("filename"):
            pass
        else:
            body = ""
            fmt = None

    # ---- メンション ----
    mentions = content.get("m.mentions")
    user_ids: set[str] = set()
    mentions_room = False
    if isinstance(mentions, dict):
        user_ids = {str(u) for u in _list(mentions.get("user_ids"))}
        mentions_room = bool(mentions.get("room"))
    else:
        # m.mentions 非対応の古いクライアント向けのフォールバック判定
        if ctx.my_user_id and (ctx.my_user_id in body or (fmt and ctx.my_user_id in fmt)):
            user_ids.add(ctx.my_user_id)
        if "@room" in body:
            mentions_room = True

    role_mentions = [str(r) for r in _list(content.get(ROLE_MENTIONS_KEY)) if isinstance(r, str)]

    return ChatMessage(
        room_id=room_id, event_id=event_id, sender=sender,
        sender_name=ctx.name_of(sender), body=body, formatted_body=fmt,
        timestamp=ts, msgtype=msgtype, attachments=attachments, reply_to=reply,
        mentioned_user_ids=user_ids, mentions_room=mentions_room,
        role_mentions=role_mentions, txn_id=txn_id,
    )
