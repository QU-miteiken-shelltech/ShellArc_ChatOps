"""MessageTypeBar : メッセージ入力欄。

* Enter で送信 / Shift+Enter で改行 / Esc で返信キャンセル
* "@" を入力するとメンション候補 (メンバー・ロール・@everyone) をポップアップ表示
  ↑↓ で選択、Enter / Tab で確定
* ⊕ ボタン or ドラッグ&ドロップでファイル添付
* 😀 ボタンで絵文字挿入
* 返信中は上部に「○○ に返信中」バナー (@ オン/オフ で返信相手へのメンション切替)
"""

from __future__ import annotations

import html
import re

from PySide6.QtCore import QPoint, Qt, Signal
from PySide6.QtGui import QColor, QFontMetrics, QKeyEvent, QTextCursor
from PySide6.QtWidgets import (
    QFileDialog, QFrame, QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QPlainTextEdit,
    QPushButton, QToolButton, QVBoxLayout, QWidget,
)

from ..chat.models import ChatMessage, MemberInfo, MentionTarget, RoleSet

from .common import clear_layout
from .emoji_picker import EmojiPicker
from .styles import TEXT_MUTED

_MENTION_QUERY_RE = re.compile(r"(?:^|\s)@([^\s@]{0,40})$")


class _TypeEdit(QPlainTextEdit):
    submit = Signal()
    escape = Signal()
    nav = Signal(int)
    accept_completion = Signal()
    files_dropped = Signal(list)

    MAX_LINES = 10

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("TypeEdit")
        self.popup_active = False
        self.setTabChangesFocus(False)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.document().setDocumentMargin(4)
        self.document().contentsChanged.connect(self._fit)
        self._fit()

    def _fit(self) -> None:
        fm = QFontMetrics(self.font())
        lines = max(1, min(self.MAX_LINES, int(self.document().size().height())))
        self.setFixedHeight(lines * fm.lineSpacing() + 18)

    def keyPressEvent(self, e: QKeyEvent) -> None:
        key = e.key()
        if self.popup_active:
            if key == Qt.Key_Up:
                self.nav.emit(-1)
                return
            if key == Qt.Key_Down:
                self.nav.emit(1)
                return
            if key in (Qt.Key_Tab, Qt.Key_Return, Qt.Key_Enter):
                self.accept_completion.emit()
                return
            if key == Qt.Key_Escape:
                self.escape.emit()
                return
        if key in (Qt.Key_Return, Qt.Key_Enter) and not (e.modifiers() & Qt.ShiftModifier):
            self.submit.emit()
            return
        if key == Qt.Key_Escape:
            self.escape.emit()
            return
        super().keyPressEvent(e)

    # ---- ファイルのドロップ / 貼り付け ----
    def canInsertFromMimeData(self, source) -> bool:
        return source.hasUrls() or super().canInsertFromMimeData(source)

    def insertFromMimeData(self, source) -> None:
        if source.hasUrls():
            files = [u.toLocalFile() for u in source.urls() if u.isLocalFile()]
            if files:
                self.files_dropped.emit(files)
                return
        super().insertFromMimeData(source)


class MentionPopup(QFrame):
    """入力欄の上に重ねて出す候補リスト (フォーカスを奪わないようウィンドウ内オーバーレイ)。"""

    chosen = Signal(object)   # MentionTarget

    def __init__(self, parent: QWidget):
        super().__init__(parent)
        self.setObjectName("MentionPopup")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(8, 8, 8, 8)
        lay.setSpacing(4)
        title = QLabel("メンバー / ロール")
        title.setStyleSheet(f"color:{TEXT_MUTED}; font-size:12px; font-weight:700;")
        lay.addWidget(title)
        self.list = QListWidget()
        self.list.setObjectName("MentionList")
        self.list.setFocusPolicy(Qt.NoFocus)
        self.list.itemClicked.connect(lambda it: self.chosen.emit(it.data(Qt.UserRole)))
        lay.addWidget(self.list)
        self.hide()

    def set_items(self, targets: list[MentionTarget], roles: RoleSet) -> None:
        self.list.clear()
        for t in targets:
            if t.kind == "user":
                text = f"{t.display}    {t.target_id}"
            elif t.kind == "role":
                text = f"@{t.display}    ロール"
            else:
                text = f"@{t.display}    このチャンネルの全員に通知"
            it = QListWidgetItem(text)
            it.setData(Qt.UserRole, t)
            if t.kind == "role":
                role = roles.get(t.target_id)
                if role:
                    it.setForeground(QColor(role.color))
            self.list.addItem(it)
        if targets:
            self.list.setCurrentRow(0)
        rows = min(len(targets), 8)
        self.list.setFixedHeight(max(rows, 1) * 34 + 4)
        self.adjustSize()

    def move_sel(self, d: int) -> None:
        n = self.list.count()
        if n:
            self.list.setCurrentRow((self.list.currentRow() + d) % n)

    def current(self) -> MentionTarget | None:
        it = self.list.currentItem()
        return it.data(Qt.UserRole) if it else None


class MessageTypeBar(QFrame):
    # text, mentions(list[MentionTarget]), reply_to(ChatMessage|None), mention_reply(bool), files(list[str])
    send_requested = Signal(str, list, object, bool, list)
    reply_cancelled = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("MessageTypeBar")
        self._reply_to: ChatMessage | None = None
        self._mentions: list[MentionTarget] = []
        self._files: list[str] = []
        self._members: list[MemberInfo] = []
        self._roles = RoleSet()
        self._my_user_id = ""
        self._query_start: int | None = None
        self._popup: MentionPopup | None = None

        outer = QVBoxLayout(self)
        outer.setContentsMargins(16, 0, 16, 8)
        outer.setSpacing(0)

        # ---- 返信バナー ----
        self.reply_banner = QFrame()
        self.reply_banner.setObjectName("ReplyBanner")
        rb = QHBoxLayout(self.reply_banner)
        rb.setContentsMargins(16, 6, 8, 6)
        self.reply_label = QLabel()
        self.reply_label.setTextFormat(Qt.RichText)
        self.mention_toggle = QPushButton("@ オン")
        self.mention_toggle.setObjectName("MentionToggle")
        self.mention_toggle.setCheckable(True)
        self.mention_toggle.setChecked(True)
        self.mention_toggle.setToolTip("返信相手にメンション通知を送るか")
        self.mention_toggle.toggled.connect(lambda on: self.mention_toggle.setText("@ オン" if on else "@ オフ"))
        close = QToolButton()
        close.setObjectName("TypeBarButton")
        close.setText("✕")
        close.setToolTip("返信をキャンセル (Esc)")
        close.clicked.connect(self.cancel_reply)
        rb.addWidget(self.reply_label, 1)
        rb.addWidget(self.mention_toggle)
        rb.addWidget(close)
        self.reply_banner.hide()
        outer.addWidget(self.reply_banner)

        # ---- 添付ファイル一覧 ----
        self.attach_row = QWidget()
        self.attach_layout = QHBoxLayout(self.attach_row)
        self.attach_layout.setContentsMargins(0, 6, 0, 6)
        self.attach_layout.setSpacing(6)
        self.attach_row.hide()
        outer.addWidget(self.attach_row)

        # ---- 入力ボックス ----
        box = QFrame()
        box.setObjectName("TypeBox")
        bl = QHBoxLayout(box)
        bl.setContentsMargins(8, 4, 8, 4)
        bl.setSpacing(4)
        self.attach_btn = QToolButton()
        self.attach_btn.setObjectName("TypeBarButton")
        self.attach_btn.setText("⊕")
        self.attach_btn.setToolTip("ファイルをアップロード")
        self.attach_btn.clicked.connect(self._pick_files)
        self.edit = _TypeEdit()
        self.edit.submit.connect(self._submit)
        self.edit.escape.connect(self._on_escape)
        self.edit.nav.connect(lambda d: self._popup and self._popup.move_sel(d))
        self.edit.accept_completion.connect(self._accept_current)
        self.edit.files_dropped.connect(self.add_files)
        self.edit.textChanged.connect(self._update_completion)
        self.edit.cursorPositionChanged.connect(self._update_completion)
        self.emoji_btn = QToolButton()
        self.emoji_btn.setObjectName("TypeBarButton")
        self.emoji_btn.setText("😀")
        self.emoji_btn.setToolTip("絵文字")
        self.emoji_btn.clicked.connect(self._open_emoji)
        bl.addWidget(self.attach_btn, 0, Qt.AlignTop)
        bl.addWidget(self.edit, 1)
        bl.addWidget(self.emoji_btn, 0, Qt.AlignTop)
        outer.addWidget(box)
        self.setAcceptDrops(True)

    # ==================================================================
    # 公開 API
    # ==================================================================
    def set_channel(self, name: str, can_send: bool = True, reason: str = "") -> None:
        self.edit.setPlaceholderText(f"#{name} へメッセージを送信" if can_send else reason)
        self.edit.setReadOnly(not can_send)
        self.attach_btn.setEnabled(can_send)
        self.cancel_reply()
        self.clear_files()

    def set_my_user_id(self, uid: str) -> None:
        self._my_user_id = uid

    def set_candidates(self, members: list[MemberInfo], roles: RoleSet) -> None:
        self._members = members
        self._roles = roles

    def start_reply(self, msg: ChatMessage) -> None:
        self._reply_to = msg
        self.reply_label.setText(f"<b>{html.escape(msg.sender_name)}</b> に返信中")
        own = msg.sender == self._my_user_id
        self.mention_toggle.setVisible(not own)
        self.mention_toggle.setChecked(True)
        self.reply_banner.show()
        self.focus_input()

    def cancel_reply(self) -> None:
        had = self._reply_to is not None
        self._reply_to = None
        self.reply_banner.hide()
        if had:
            self.reply_cancelled.emit()

    def insert_text(self, text: str) -> None:
        self.edit.insertPlainText(text)
        self.focus_input()

    def insert_mention(self, target: MentionTarget) -> None:
        """外部 (ユーザー名クリックなど) からメンションを挿入する。"""
        cur = self.edit.textCursor()
        before = self.edit.toPlainText()[:cur.position()]
        prefix = "" if not before or before.endswith((" ", "\n")) else " "
        self.edit.insertPlainText(prefix + target.token + " ")
        self._mentions.append(target)
        self.focus_input()

    def focus_input(self) -> None:
        self.edit.setFocus()

    def add_files(self, paths: list[str]) -> None:
        for p in paths:
            if p and p not in self._files:
                self._files.append(p)
        self._render_files()

    def clear_files(self) -> None:
        self._files.clear()
        self._render_files()

    # ==================================================================
    # 送信
    # ==================================================================
    def _submit(self) -> None:
        if self.edit.isReadOnly():
            return
        text = self.edit.toPlainText().strip()
        if not text and not self._files:
            return
        self.send_requested.emit(text, list(self._mentions), self._reply_to,
                                 self.mention_toggle.isChecked(), list(self._files))
        self.edit.clear()
        self._mentions.clear()
        self.clear_files()
        self.cancel_reply()
        self._hide_popup()

    def _on_escape(self) -> None:
        if self._popup and self._popup.isVisible():
            self._hide_popup()
        else:
            self.cancel_reply()

    # ==================================================================
    # メンション補完
    # ==================================================================
    def _candidates(self, query: str) -> list[MentionTarget]:
        q = query.lower()
        out: list[MentionTarget] = []
        for name in ("everyone", "here"):
            if name.startswith(q):
                out.append(MentionTarget("room", "@room", name))
        for r in self._roles.roles:
            if r.mentionable and q in r.name.lower():
                out.append(MentionTarget("role", r.role_id, r.name))
        for m in self._members:
            if m.user_id == self._my_user_id:
                continue
            if q in m.display_name.lower() or q in m.user_id.lower():
                out.append(MentionTarget("user", m.user_id, m.display_name))
        # 前方一致を優先
        out.sort(key=lambda t: (not t.display.lower().startswith(q), t.kind != "user", t.display.lower()))
        return out[:20]

    def _update_completion(self) -> None:
        cur = self.edit.textCursor()
        before = self.edit.toPlainText()[:cur.position()]
        m = _MENTION_QUERY_RE.search(before)
        if not m:
            self._hide_popup()
            return
        query = m.group(1)
        self._query_start = cur.position() - len(query) - 1
        cands = self._candidates(query)
        if not cands:
            self._hide_popup()
            return
        self._show_popup(cands)

    def _ensure_popup(self) -> MentionPopup:
        if self._popup is None:
            # 利用側アプリのウィンドウではなく、チャット画面の中に重ねる
            self._popup = MentionPopup(self.parentWidget())
            self._popup.chosen.connect(self._insert_mention)
        return self._popup

    def _show_popup(self, cands: list[MentionTarget]) -> None:
        p = self._ensure_popup()
        p.set_items(cands, self._roles)
        width = self.edit.width() + 60
        p.setFixedWidth(width)
        p.adjustSize()
        top_left = self.edit.mapTo(self.parentWidget(), QPoint(-40, 0))
        p.move(max(top_left.x(), 0), max(top_left.y() - p.height() - 8, 0))
        p.show()
        p.raise_()
        self.edit.popup_active = True

    def _hide_popup(self) -> None:
        if self._popup is not None:
            self._popup.hide()
        self.edit.popup_active = False
        self._query_start = None

    def _accept_current(self) -> None:
        if self._popup is not None and (t := self._popup.current()) is not None:
            self._insert_mention(t)
        else:
            self._hide_popup()

    def _insert_mention(self, t: MentionTarget) -> None:
        if self._query_start is None:
            return
        cur = self.edit.textCursor()
        end = cur.position()
        cur.setPosition(self._query_start)
        cur.setPosition(end, QTextCursor.KeepAnchor)
        cur.insertText(t.token + " ")
        self.edit.setTextCursor(cur)
        self._mentions.append(t)
        self._hide_popup()
        self.focus_input()

    # ==================================================================
    # 添付
    # ==================================================================
    def _pick_files(self) -> None:
        files, _ = QFileDialog.getOpenFileNames(self, "アップロードするファイルを選択")
        if files:
            self.add_files(files)

    def _render_files(self) -> None:
        clear_layout(self.attach_layout)
        for p in self._files:
            chip = QFrame()
            chip.setObjectName("AttachChip")
            cl = QHBoxLayout(chip)
            cl.setContentsMargins(10, 6, 4, 6)
            name = p.replace("\\", "/").rsplit("/", 1)[-1]
            lab = QLabel(f"📎 {html.escape(name)}")
            lab.setToolTip(p)
            rm = QToolButton()
            rm.setObjectName("TypeBarButton")
            rm.setText("✕")
            rm.setToolTip("添付を取り消す")
            rm.clicked.connect(lambda _=False, path=p: self._remove_file(path))
            cl.addWidget(lab)
            cl.addWidget(rm)
            self.attach_layout.addWidget(chip)
        self.attach_layout.addStretch(1)
        self.attach_row.setVisible(bool(self._files))

    def _remove_file(self, path: str) -> None:
        if path in self._files:
            self._files.remove(path)
        self._render_files()

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e):
        files = [u.toLocalFile() for u in e.mimeData().urls() if u.isLocalFile()]
        if files:
            self.add_files(files)
            e.acceptProposedAction()

    # ==================================================================
    # 絵文字
    # ==================================================================
    def _open_emoji(self) -> None:
        picker = EmojiPicker(self)
        picker.emoji_selected.connect(self.insert_text)
        picker.popup_at(self.emoji_btn.mapToGlobal(QPoint(-300, -8)))
