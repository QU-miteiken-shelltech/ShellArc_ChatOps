"""テキスト整形。

* markdown_to_html : Discord 風の簡易 Markdown -> Matrix 用 HTML (送信時)
* sanitize_for_display : 受信 HTML を安全な Qt リッチテキストに変換 (表示時)
* MessageRenderer : メッセージ本文の表示 HTML を作り、メンション判定をする

対応 Markdown: **太字** *斜体* __下線__ ~~取り消し~~ `コード` ```コードブロック```
||スポイラー|| > 引用 と URL 自動リンク。
"""

from __future__ import annotations

import html
import re
from html.parser import HTMLParser
from typing import Callable
from urllib.parse import unquote

from .models import ChatMessage, RoleSet

def normalize_channel_name(name: str) -> str:
    """Discord 同様: 前後空白除去・空白をハイフンに・英字は小文字化。"""
    name = re.sub(r"\s+", "-", name.strip())
    return name.lower()[:100]


# ---- 表示スタイル (Discord ダークテーマ準拠) -----------------------------------
MENTION_STYLE = "background-color:#3c4270; color:#c9cdfb; font-weight:600;"
MENTION_ME_STYLE = "background-color:#5a4a1e; color:#f0d58c; font-weight:600;"
LINK_STYLE = "color:#00a8fc; text-decoration:none;"
CODE_STYLE = "background-color:#2b2d31; font-family:Consolas,'Courier New',monospace;"
PRE_STYLE = "background-color:#2b2d31; font-family:Consolas,'Courier New',monospace;"
SPOILER_STYLE = "background-color:#1e1f22; color:#1e1f22;"

_URL_RE = re.compile(r"https?://[^\s<>\"]+")
_MATRIX_TO_USER_RE = re.compile(r"^https://matrix\.to/#/(@[^/?]+)")


# =============================================================================
# 送信用: Markdown -> HTML
# =============================================================================
def _protect_urls(text: str) -> tuple[str, list[str]]:
    """URL 中の _ * ~ | が装飾と解釈されないよう、先に退避する。"""
    links: list[str] = []

    def repl(m: re.Match) -> str:
        url = m.group(0)
        before = m.string[:m.start()]
        while True:
            trimmed = url.rstrip(".,;:!?)]'")
            for mark in ("**", "__", "~~", "||", "*"):
                if trimmed.endswith(mark) and mark in before:   # 装飾の閉じ記号
                    trimmed = trimmed[:-len(mark)]
                    break
            if trimmed == url:
                break
            url = trimmed
        if url.endswith("//"):   # ホスト名が無い
            return m.group(0)
        e = html.escape(url, quote=False).replace('"', "&quot;")
        links.append(f'<a href="{e}">{e}</a>')
        return f"\x01{len(links) - 1}\x01" + m.group(0)[len(url):]

    return _URL_RE.sub(repl, text.replace("\x01", "")), links


def _inline_md(text: str) -> str:
    segs = re.split(r"`([^`\n]+)`", text)
    out = []
    for i, s in enumerate(segs):
        if i % 2 == 1:
            out.append(f"<code>{html.escape(s, quote=False)}</code>")
            continue
        s, links = _protect_urls(s)
        e = html.escape(s, quote=False)
        e = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", e)
        e = re.sub(r"__(.+?)__", r"<u>\1</u>", e)
        e = re.sub(r"(?<![\w*])\*(?!\s)(.+?)(?<!\s)\*(?![\w*])", r"<em>\1</em>", e)
        e = re.sub(r"~~(.+?)~~", r"<del>\1</del>", e)
        e = re.sub(r"\|\|(.+?)\|\|", r'<span data-mx-spoiler="">\1</span>', e)
        e = re.sub("\x01(\\d+)\x01", lambda m: links[int(m.group(1))], e)
        out.append(e)
    return "".join(out)


def _block_md(text: str) -> str:
    """引用 (> ) と改行を処理する。"""
    lines = text.split("\n")
    out: list[str] = []
    quote: list[str] = []

    def flush_quote():
        if quote:
            out.append("<blockquote>" + "<br>".join(_inline_md(q) for q in quote) + "</blockquote>")
            quote.clear()

    plain: list[str] = []

    def flush_plain():
        if plain:
            out.append("<br>".join(_inline_md(p) for p in plain))
            plain.clear()

    for line in lines:
        if line.startswith("> "):
            flush_plain()
            quote.append(line[2:])
        else:
            flush_quote()
            plain.append(line)
    flush_quote()
    flush_plain()
    return "".join(out)


def markdown_to_html(text: str) -> str:
    parts = re.split(r"```(?:[\w+-]*\n)?(.*?)```", text, flags=re.S)
    out = []
    for i, part in enumerate(parts):
        if i % 2 == 1:
            out.append(f"<pre><code>{html.escape(part.strip(chr(10)), quote=False)}</code></pre>")
        elif part:
            out.append(_block_md(part))
    return "".join(out)


def plain_equivalent(text: str) -> str:
    """Markdown 変換しなかった場合の HTML (formatted_body が必要か判定する用)。"""
    return html.escape(text, quote=False).replace("\n", "<br>")


# =============================================================================
# 表示用: 受信 HTML のサニタイズ + Qt リッチテキスト化
# =============================================================================
_ALLOWED = {
    "b", "strong", "i", "em", "u", "s", "del", "strike", "code", "pre", "br", "p",
    "a", "blockquote", "ul", "ol", "li", "span", "font", "h1", "h2", "h3", "h4",
    "h5", "h6", "hr", "sub", "sup", "div",
}
_VOID = {"br", "hr"}


class _Sanitizer(HTMLParser):
    def __init__(self, renderer: "MessageRenderer"):
        super().__init__(convert_charrefs=True)
        self.r = renderer
        self.out: list[str] = []
        self.stack: list[tuple[str, str]] = []   # (tag, 閉じHTML)
        self.skip_depth = 0
        self.need_at = False

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        if tag == "mx-reply":
            self.skip_depth += 1
            return
        if self.skip_depth or tag not in _ALLOWED:
            return
        a = dict(attrs)
        if tag in _VOID:
            self.out.append(f"<{tag}>")
            return
        if tag == "a":
            href = a.get("href") or ""
            m = _MATRIX_TO_USER_RE.match(href)
            if m:
                uid = unquote(m.group(1))
                style = MENTION_ME_STYLE if uid == self.r.my_user_id else MENTION_STYLE
                self.out.append(f'<a href="mention:{html.escape(uid)}" style="text-decoration:none;">'
                                f'<span style="{style}">')
                self.stack.append(("a", "</span></a>"))
                self.need_at = True
                return
            if href.startswith(("http://", "https://", "mailto:")):
                self.out.append(f'<a href="{html.escape(href)}" style="{LINK_STYLE}">')
                self.stack.append(("a", "</a>"))
                return
            self.stack.append(("a", ""))
            return
        if tag == "span":
            if "data-mx-spoiler" in a:
                self.out.append(f'<span style="{SPOILER_STYLE}" title="スポイラー (選択すると読めます)">')
            elif a.get("data-mx-color"):
                self.out.append(f'<span style="color:{html.escape(a["data-mx-color"])};">')
            else:
                self.out.append("<span>")
            self.stack.append(("span", "</span>"))
            return
        if tag == "font":
            color = a.get("color") or a.get("data-mx-color")
            self.out.append(f'<span style="color:{html.escape(color)};">' if color else "<span>")
            self.stack.append(("font", "</span>"))
            return
        if tag == "code":
            self.out.append(f'<code style="{CODE_STYLE}">')
            self.stack.append(("code", "</code>"))
            return
        if tag == "pre":
            self.out.append(f'<pre style="{PRE_STYLE}">')
            self.stack.append(("pre", "</pre>"))
            return
        self.out.append(f"<{tag}>")
        self.stack.append((tag, f"</{tag}>"))

    def handle_endtag(self, tag):
        tag = tag.lower()
        if tag == "mx-reply":
            self.skip_depth = max(0, self.skip_depth - 1)
            return
        if self.skip_depth:
            return
        for i in range(len(self.stack) - 1, -1, -1):
            if self.stack[i][0] == tag:
                while len(self.stack) > i:
                    self.out.append(self.stack.pop()[1])
                return

    def handle_data(self, data):
        if self.skip_depth:
            return
        text = html.escape(data, quote=False)
        if self.need_at:
            self.need_at = False
            if not text.startswith("@"):
                text = "@" + text
            self.out.append(text)
            return
        in_link = any(t == "a" for t, _ in self.stack)
        self.out.append(text if in_link else self.r.highlight_text_mentions(text))

    def result(self) -> str:
        while self.stack:
            self.out.append(self.stack.pop()[1])
        return "".join(self.out)


def sanitize_for_display(html_text: str, renderer: "MessageRenderer") -> str:
    p = _Sanitizer(renderer)
    try:
        p.feed(html_text)
        p.close()
    except Exception:  # 壊れた HTML は素のテキストとして表示
        return html.escape(html_text)
    return p.result()


# =============================================================================
# MessageRenderer
# =============================================================================
class MessageRenderer:
    """メッセージ表示に必要な情報 (自分の ID・表示名・ロール) を保持する。"""

    def __init__(self, name_of: Callable[[str], str] | None = None):
        self.my_user_id = ""
        self.roles = RoleSet()
        self._name_of = name_of or (lambda uid: uid)
        self._role_re: re.Pattern | None = None

    # ---- 設定 ----
    def set_roles(self, roles: RoleSet) -> None:
        self.roles = roles
        names = sorted((re.escape(html.escape(r.name, quote=False)) for r in roles.roles),
                       key=len, reverse=True)
        self._role_re = re.compile(r"@(" + "|".join(names) + r")(?![\w])") if names else None

    def name_of(self, uid: str) -> str:
        try:
            return self._name_of(uid)
        except Exception:
            return uid

    def color_of(self, uid: str) -> str | None:
        return self.roles.color_for(uid)

    # ---- 判定 ----
    def is_mentioning_me(self, msg: ChatMessage) -> bool:
        if not self.my_user_id or msg.sender == self.my_user_id or msg.is_system:
            return False
        if msg.mentions_room or self.my_user_id in msg.mentioned_user_ids:
            return True
        my_roles = set(self.roles.assignments.get(self.my_user_id, []))
        return bool(my_roles.intersection(msg.role_mentions))

    # ---- 描画 ----
    def highlight_text_mentions(self, escaped: str) -> str:
        escaped = re.sub(r"@(everyone|here|room)\b",
                         lambda m: f'<span style="{MENTION_STYLE}">{m.group(0)}</span>', escaped)
        if self._role_re is not None:
            def repl(m):
                role = self.roles.find_by_name(html.unescape(m.group(1)))
                color = role.color if role else "#c9cdfb"
                return (f'<span style="background-color:#3a3c43; color:{color}; font-weight:600;">'
                        f'{m.group(0)}</span>')
            escaped = self._role_re.sub(repl, escaped)
        return escaped

    def render_body(self, msg: ChatMessage) -> str:
        if msg.formatted_body:
            out = sanitize_for_display(msg.formatted_body, self)
        else:
            out = sanitize_for_display(markdown_to_html(msg.body), self)
        if msg.msgtype == "m.emote":
            out = f"<i>* {html.escape(msg.sender_name)} {out}</i>"
        if msg.edited:
            out += ' <span style="color:#949ba4; font-size:small;">(編集済み)</span>'
        return out

    def render_preview(self, text: str, limit: int = 80) -> str:
        one = " ".join(text.split())
        if len(one) > limit:
            one = one[:limit] + "…"
        return html.escape(one)
