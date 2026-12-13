"""送信するメッセージ content の組み立て (メンション・返信・Markdown)。

* ユーザーメンション: 本文の "@表示名" を matrix.to ピル (HTML リンク) に置換し、
  `m.mentions.user_ids` に追加 (Matrix 公式仕様 v1.7+ の方式)
* @everyone / @room: `m.mentions.room = true`
* @ロール名: そのロールを持つ全員を `m.mentions.user_ids` に展開し、
  独自キー `org.chatops.role_mentions` にロール ID を記録
* 返信: `m.relates_to.m.in_reply_to` (仕様 v1.13 に従いフォールバック引用は付けない)
"""

from __future__ import annotations

import html
from urllib.parse import quote

from .config import ROLE_MENTIONS_KEY
from .formatting import markdown_to_html, plain_equivalent
from .models import ChatMessage, MentionTarget, RoleSet


def active_mentions(text: str, targets: list[MentionTarget]) -> list[MentionTarget]:
    """入力欄で選択されたメンションのうち、本文に今も残っているものだけ返す。"""
    seen: set[tuple[str, str]] = set()
    out = []
    for t in targets:
        if t.token in text and (t.kind, t.target_id) not in seen:
            seen.add((t.kind, t.target_id))
            out.append(t)
    return out


def build_text_content(
    text: str,
    mentions: list[MentionTarget],
    roles: RoleSet,
    my_user_id: str,
    reply_to: ChatMessage | None = None,
    mention_reply_author: bool = True,
) -> dict:
    mentions = active_mentions(text, mentions)
    content: dict = {"msgtype": "m.text", "body": text}

    user_ids: set[str] = set()
    role_ids: list[str] = []
    room = False

    # ---- HTML 化 (Markdown -> HTML -> ピル置換) ----
    html_body = markdown_to_html(text)
    placeholders: dict[str, str] = {}
    for idx, t in enumerate(sorted(mentions, key=lambda m: len(m.display), reverse=True)):
        token_html = html.escape(t.token, quote=False)
        if token_html not in html_body:
            continue
        ph = f"\x00{idx}\x00"
        if t.kind == "user":
            pill = f'<a href="https://matrix.to/#/{quote(t.target_id, safe="@:")}">{html.escape(t.display)}</a>'
            user_ids.add(t.target_id)
        elif t.kind == "role":
            role = roles.get(t.target_id)
            color = role.color if role else "#99aab5"
            pill = f'<font data-mx-color="{color}" color="{color}"><strong>{token_html}</strong></font>'
            role_ids.append(t.target_id)
            user_ids.update(roles.users_with_role(t.target_id))
        else:  # room
            pill = f"<strong>{token_html}</strong>"
            room = True
        html_body = html_body.replace(token_html, ph)
        placeholders[ph] = pill
    for ph, pill in placeholders.items():
        html_body = html_body.replace(ph, pill)

    # ---- 返信 ----
    if reply_to is not None and not reply_to.is_local:
        content["m.relates_to"] = {"m.in_reply_to": {"event_id": reply_to.event_id}}
        if mention_reply_author and reply_to.sender:
            user_ids.add(reply_to.sender)

    user_ids.discard(my_user_id)  # 自分自身はメンション対象にしない

    if html_body != plain_equivalent(text):
        content["format"] = "org.matrix.custom.html"
        content["formatted_body"] = html_body

    m_mentions: dict = {}
    if user_ids:
        m_mentions["user_ids"] = sorted(user_ids)
    if room:
        m_mentions["room"] = True
    content["m.mentions"] = m_mentions   # 空でも付ける (= 「誰もメンションしていない」の明示)
    if role_ids:
        content[ROLE_MENTIONS_KEY] = role_ids
    return content


def build_file_content(
    filename: str, mxc_url: str, mimetype: str, size: int,
    width: int | None = None, height: int | None = None,
    reply_to: ChatMessage | None = None,
) -> dict:
    is_image = mimetype.startswith("image/")
    info: dict = {"mimetype": mimetype, "size": size}
    if is_image and width and height:
        info["w"], info["h"] = int(width), int(height)
    content = {
        "msgtype": "m.image" if is_image else (
            "m.video" if mimetype.startswith("video/") else
            "m.audio" if mimetype.startswith("audio/") else "m.file"),
        "body": filename,
        "filename": filename,
        "url": mxc_url,
        "info": info,
        "m.mentions": {},
    }
    if reply_to is not None and not reply_to.is_local:
        content["m.relates_to"] = {"m.in_reply_to": {"event_id": reply_to.event_id}}
    return content


def build_reaction_content(target_event_id: str, key: str) -> dict:
    return {"m.relates_to": {"rel_type": "m.annotation", "event_id": target_event_id, "key": key}}
