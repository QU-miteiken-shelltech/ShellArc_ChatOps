"""MessageWidget : 1 件のメッセージを表示するボックス。

送信者 (アバター・名前・ロール色・時刻)、返信先プレビュー、本文 (Markdown / メンション)、
添付ファイル (画像サムネイル / ファイル)、リアクション、ローカル表示の注記を描画します。
マウスを乗せると右上にツールバー (リアクション / 返信 / 削除) が出ます。

連続投稿の「まとめ表示」(compact) と日付区切りの表示は ChatArea が制御します。
"""

from __future__ import annotations

import html

from PySide6.QtCore import QPoint, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QPixmap
from PySide6.QtWidgets import (
    QApplication, QFrame, QHBoxLayout, QLabel, QMenu, QPushButton, QSizePolicy, QToolButton,
    QVBoxLayout, QWidget,
)

from ..chat.formatting import MessageRenderer
from ..chat.media_cache import MediaCache
from ..chat.models import Attachment, ChatMessage, SendState

from .common import Avatar, ClickableLabel, FlowLayout, clear_layout, format_clock, format_date_divider, format_size, format_timestamp
from .emoji_picker import QUICK_REACTIONS
from .styles import GREEN, TEXT_MUTED, repolish

GUTTER = 56          # アバター列の幅
IMG_MAX_W, IMG_MAX_H = 400, 300


def _wrap_label(text: str = "", name: str = "") -> QLabel:
    lab = QLabel(text)
    if name:
        lab.setObjectName(name)
    lab.setWordWrap(True)
    lab.setTextFormat(Qt.RichText)
    sp = QSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
    sp.setHeightForWidth(True)
    lab.setSizePolicy(sp)
    return lab


class HoverToolbar(QFrame):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("HoverToolbar")
        self.lay = QHBoxLayout(self)
        self.lay.setContentsMargins(2, 2, 2, 2)
        self.lay.setSpacing(0)

    def add(self, text: str, tip: str, slot) -> QToolButton:
        b = QToolButton(self)
        b.setObjectName("HoverButton")
        b.setText(text)
        b.setToolTip(tip)
        b.setCursor(Qt.PointingHandCursor)
        b.clicked.connect(slot)
        self.lay.addWidget(b)
        return b


class MessageWidget(QFrame):
    reply_requested = Signal(object)                 # ChatMessage
    reaction_toggled = Signal(object, str)           # ChatMessage, key
    reaction_picker_requested = Signal(object, QPoint)
    delete_requested = Signal(object)
    download_requested = Signal(object, object)      # ChatMessage, Attachment
    retry_requested = Signal(object)
    discard_requested = Signal(object)               # 失敗エコー / ローカルメッセージを消す
    mention_clicked = Signal(str)                    # user_id
    reply_jump_requested = Signal(str)               # event_id

    def __init__(self, msg: ChatMessage, renderer: MessageRenderer, media: MediaCache | None,
                 can_moderate: bool = False, parent=None):
        super().__init__(parent)
        self.setObjectName("MessageWidget")
        self.msg = msg
        self.renderer = renderer
        self.media = media
        self.can_moderate = can_moderate
        self.compact = False
        self._attach_sig: tuple = ()
        self._accent: str | None = None
        self.setAttribute(Qt.WA_Hover, True)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        # ---- 日付区切り ----
        self.date_divider = QFrame()
        self.date_divider.setObjectName("DateDivider")
        dl = QHBoxLayout(self.date_divider)
        dl.setContentsMargins(16, 12, 16, 4)
        l1, l2 = QFrame(), QFrame()
        l1.setObjectName("DateLine")
        l2.setObjectName("DateLine")
        self.date_label = QLabel()
        dl.addWidget(l1, 1)
        dl.addWidget(self.date_label)
        dl.addWidget(l2, 1)
        self.date_divider.hide()
        outer.addWidget(self.date_divider)

        if msg.is_system:
            self._build_system(outer)
            return

        self.content = QWidget()
        cl = QVBoxLayout(self.content)
        cl.setContentsMargins(16, 2, 48, 2)
        cl.setSpacing(0)
        outer.addWidget(self.content)

        # ---- 返信先プレビュー ----
        self.reply_label = ClickableLabel()
        self.reply_label.setObjectName("ReplyPreview")
        self.reply_label.setTextFormat(Qt.RichText)
        self.reply_label.setCursor(Qt.PointingHandCursor)
        self.reply_label.setContentsMargins(GUTTER - 36, 0, 0, 2)
        self.reply_label.clicked.connect(self._on_reply_click)
        self.reply_label.hide()
        cl.addWidget(self.reply_label)

        row = QHBoxLayout()
        row.setSpacing(0)
        row.setContentsMargins(0, 0, 0, 0)
        cl.addLayout(row)

        # ---- 左ガター (アバター or ホバー時刻) ----
        self.gutter = QWidget()
        self.gutter.setFixedWidth(GUTTER)
        gl = QVBoxLayout(self.gutter)
        gl.setContentsMargins(0, 2, 0, 0)
        gl.setSpacing(0)
        self.avatar = Avatar(40)
        self.avatar.setCursor(Qt.PointingHandCursor)
        self.gutter_time = QLabel()
        self.gutter_time.setObjectName("MsgGutterTime")
        self.gutter_time.setFixedWidth(GUTTER - 8)
        self.gutter_time.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.gutter_time.hide()
        gl.addWidget(self.avatar, 0, Qt.AlignLeft | Qt.AlignTop)
        gl.addWidget(self.gutter_time, 0, Qt.AlignLeft | Qt.AlignTop)
        gl.addStretch(1)
        row.addWidget(self.gutter)

        # ---- 右側 ----
        right = QVBoxLayout()
        right.setSpacing(2)
        right.setContentsMargins(0, 0, 0, 0)
        row.addLayout(right, 1)

        self.header = QWidget()
        hl = QHBoxLayout(self.header)
        hl.setContentsMargins(0, 0, 0, 0)
        hl.setSpacing(6)
        self.author = ClickableLabel()
        self.author.setObjectName("MsgAuthor")
        self.author.setCursor(Qt.PointingHandCursor)
        self.author.clicked.connect(lambda: self.mention_clicked.emit(self.msg.sender))
        self.tag = QLabel()
        self.tag.setObjectName("MsgTag")
        self.tag.hide()
        self.time = QLabel()
        self.time.setObjectName("MsgTime")
        hl.addWidget(self.author)
        hl.addWidget(self.tag)
        hl.addWidget(self.time)
        hl.addStretch(1)
        right.addWidget(self.header)

        self.body = _wrap_label(name="MsgBody")
        self.body.setTextInteractionFlags(Qt.TextSelectableByMouse | Qt.LinksAccessibleByMouse)
        self.body.setOpenExternalLinks(False)
        self.body.linkActivated.connect(self._on_link)
        self.body.setContextMenuPolicy(Qt.NoContextMenu)
        right.addWidget(self.body)

        self.attach_box = QWidget()
        self.attach_layout = QVBoxLayout(self.attach_box)
        self.attach_layout.setContentsMargins(0, 4, 0, 0)
        self.attach_layout.setSpacing(4)
        self.attach_box.hide()
        right.addWidget(self.attach_box)

        self.reactions_box = QWidget()
        self.reactions_layout = FlowLayout(self.reactions_box, spacing=4)
        self.reactions_box.hide()
        right.addWidget(self.reactions_box)

        self.note = _wrap_label(name="MsgLocalNote")
        self.note.linkActivated.connect(self._on_note_link)
        self.note.hide()
        right.addWidget(self.note)

        # ---- ホバーツールバー ----
        self.toolbar = HoverToolbar(self)
        self.btn_react = self.toolbar.add("😀", "リアクションを付ける", self._open_picker)
        self.btn_reply = self.toolbar.add("↩", "返信", lambda: self.reply_requested.emit(self.msg))
        self.btn_delete = self.toolbar.add("🗑", "メッセージを削除", lambda: self.delete_requested.emit(self.msg))
        self.toolbar.hide()

        self.render()

    # ==================================================================
    # システムメッセージ (参加/退出)
    # ==================================================================
    def _build_system(self, outer: QVBoxLayout) -> None:
        w = QWidget()
        lay = QHBoxLayout(w)
        lay.setContentsMargins(16, 4, 48, 4)
        arrow = QLabel("→")
        arrow.setFixedWidth(GUTTER)
        arrow.setAlignment(Qt.AlignCenter)
        arrow.setStyleSheet(f"color:{GREEN}; font-size:16px;")
        text = QLabel(f'{html.escape(self.msg.body)}  <span style="color:{TEXT_MUTED}; font-size:12px;">'
                      f'{format_timestamp(self.msg.timestamp)}</span>')
        text.setObjectName("MsgSystem")
        text.setTextFormat(Qt.RichText)
        lay.addWidget(arrow)
        lay.addWidget(text, 1)
        outer.addWidget(w)

    # ==================================================================
    # 描画
    # ==================================================================
    def render(self) -> None:
        if self.msg.is_system:
            return
        m = self.msg
        r = self.renderer

        # 送信者
        color = r.color_of(m.sender)
        self.avatar.set_user(m.sender, m.sender_name, None)
        self.author.setText(html.escape(m.sender_name))
        self.author.setStyleSheet(f"color:{color};" if color else "")
        self.author.setToolTip(m.sender)
        if m.author_tag:
            self.tag.setText(m.author_tag)
            self.tag.show()
        else:
            self.tag.hide()
        self.time.setText(format_timestamp(m.timestamp))
        self.gutter_time.setText(format_clock(m.timestamp))

        # 返信先
        if m.reply_to is not None:
            rp = m.reply_to
            rc = r.color_of(rp.sender) or "#f2f3f5"
            name = html.escape(rp.sender_name or rp.sender or "…")
            preview = r.render_preview(rp.preview) if rp.resolved else "読み込み中…"
            self.reply_label.setText(
                f'<span style="color:#4e5058;">╭─</span> '
                f'<span style="color:{rc}; font-weight:600;">@{name}</span> '
                f'<span style="color:{TEXT_MUTED};">{preview}</span>')
            self.reply_label.show()
        else:
            self.reply_label.hide()

        # 本文
        has_text = bool(m.body or m.formatted_body)
        self.body.setVisible(has_text)
        if has_text:
            self.body.setText(r.render_body(m))
        self.body.setProperty("pending", m.send_state == SendState.PENDING)
        self.body.setProperty("failed", m.send_state == SendState.FAILED)
        repolish(self.body)

        self._render_attachments()
        self._render_reactions()
        self._render_note()

        # 左ボーダー / メンション強調
        mentioned = r.is_mentioning_me(m)
        self.setProperty("mentioned", mentioned)
        accent = m.accent_color if (m.accent_color and not mentioned) else None
        if accent != self._accent:
            self._accent = accent
            self.setStyleSheet(f"QFrame#MessageWidget {{ border-left: 2px solid {accent}; }}" if accent else "")
        repolish(self)

        # ツールバーのボタン
        sent = m.send_state == SendState.SENT and not m.is_local
        self.btn_react.setVisible(sent and not m.encrypted)
        self.btn_reply.setVisible(sent)
        own = m.sender == r.my_user_id
        self.btn_delete.setVisible((sent and (own or self.can_moderate)) or m.is_local)
        self.btn_delete.setToolTip("このローカル表示を消す" if m.is_local else "メッセージを削除")
        self._place_toolbar()

    def _render_attachments(self) -> None:
        sig = tuple((a.mxc_url, a.local_path, a.name) for a in self.msg.attachments)
        if sig == self._attach_sig:
            return
        self._attach_sig = sig
        clear_layout(self.attach_layout)
        for att in self.msg.attachments:
            self.attach_layout.addWidget(self._image_widget(att) if att.is_image and not att.encrypted
                                         else self._file_widget(att))
        self.attach_box.setVisible(bool(self.msg.attachments))

    def _image_widget(self, att: Attachment) -> QWidget:
        lab = ClickableLabel()
        lab.setObjectName("ImageAttachment")
        lab.setCursor(Qt.PointingHandCursor)
        lab.setToolTip(f"{att.name} ({format_size(att.size)}) — クリックで保存")
        w, h = att.width or 320, att.height or 200
        scale = min(1.0, IMG_MAX_W / max(w, 1), IMG_MAX_H / max(h, 1))
        tw, th = max(int(w * scale), 40), max(int(h * scale), 40)
        lab.setFixedSize(tw, th)
        lab.setAlignment(Qt.AlignCenter)
        lab.setText("🖼")

        def set_img(img):
            if img is None:
                lab.setText("⚠ 画像を読み込めません")
                return
            pm = QPixmap.fromImage(img).scaled(tw, th, Qt.KeepAspectRatio, Qt.SmoothTransformation)
            lab.setPixmap(pm)

        if att.local_path:
            pm = QPixmap(att.local_path)
            if not pm.isNull():
                lab.setPixmap(pm.scaled(tw, th, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        elif att.mxc_url and self.media is not None:
            self.media.request(att.mxc_url, set_img, thumb=(800, 600))
        lab.clicked.connect(lambda: self.download_requested.emit(self.msg, att))
        return lab

    def _file_widget(self, att: Attachment) -> QWidget:
        box = QFrame()
        box.setObjectName("FileBox")
        box.setMaximumWidth(430)
        lay = QHBoxLayout(box)
        lay.setContentsMargins(12, 10, 12, 10)
        icon = QLabel("🔒" if att.encrypted else "📄")
        icon.setStyleSheet("font-size:28px;")
        info = QVBoxLayout()
        info.setSpacing(0)
        name = QLabel(html.escape(att.name))
        name.setObjectName("FileName")
        size = QLabel("暗号化されたファイル (非対応)" if att.encrypted else format_size(att.size))
        size.setObjectName("FileSize")
        info.addWidget(name)
        info.addWidget(size)
        lay.addWidget(icon)
        lay.addLayout(info, 1)
        if att.mxc_url and not att.encrypted:
            dl = QToolButton()
            dl.setObjectName("HoverButton")
            dl.setText("⬇")
            dl.setToolTip("ダウンロード")
            dl.clicked.connect(lambda: self.download_requested.emit(self.msg, att))
            lay.addWidget(dl)
        return box

    def _render_reactions(self) -> None:
        clear_layout(self.reactions_layout)
        reactions = {k: v for k, v in self.msg.reactions.items() if v}
        if not reactions:
            self.reactions_box.hide()
            return
        me = self.renderer.my_user_id
        for key, senders in reactions.items():
            b = QPushButton(f"{key}  {len(senders)}")
            b.setObjectName("ReactionChip")
            b.setCheckable(True)
            b.setChecked(me in senders)
            b.setCursor(Qt.PointingHandCursor)
            names = [self.renderer.name_of(s) for s in list(senders)[:10]]
            more = f" 他{len(senders) - 10}人" if len(senders) > 10 else ""
            b.setToolTip(f"{'、'.join(names)}{more} が {key} でリアクションしました")
            b.clicked.connect(lambda _=False, k=key: self.reaction_toggled.emit(self.msg, k))
            self.reactions_layout.addWidget(b)
        if not self.msg.is_local:
            add = QPushButton("☺＋")
            add.setObjectName("ReactionAdd")
            add.setToolTip("リアクションを付ける")
            add.setCursor(Qt.PointingHandCursor)
            add.clicked.connect(self._open_picker)
            self.reactions_layout.addWidget(add)
        self.reactions_box.show()
        self.reactions_box.updateGeometry()

    def _render_note(self) -> None:
        m = self.msg
        if m.send_state == SendState.FAILED:
            self.note.setObjectName("MsgError")
            self.note.setText(f"⚠ 送信できませんでした ({html.escape(m.send_error[:120])}) — "
                              '<a href="retry" style="color:#00a8fc; text-decoration:none;">再送信</a> • '
                              '<a href="discard" style="color:#00a8fc; text-decoration:none;">削除</a>')
            self.note.show()
        elif m.is_local and m.local_note:
            self.note.setObjectName("MsgLocalNote")
            self.note.setText(f"👁 {html.escape(m.local_note)} • "
                              '<a href="discard" style="color:#00a8fc; text-decoration:none;">メッセージを削除</a>')
            self.note.show()
        else:
            self.note.hide()
        repolish(self.note)

    # ==================================================================
    # ChatArea から呼ばれる
    # ==================================================================
    def update_message(self, msg: ChatMessage) -> None:
        self.msg = msg
        self.render()

    def set_compact(self, compact: bool) -> None:
        if self.msg.is_system:
            return
        self.compact = compact
        self.header.setVisible(not compact)
        self.avatar.setVisible(not compact)
        reply = self.msg.reply_to is not None
        self.content.layout().setContentsMargins(16, 2 if compact else (4 if reply else 16), 48, 2)
        if compact:
            self.setMinimumHeight(28)
        self.gutter_time.setVisible(False)

    def set_show_date(self, show: bool) -> None:
        self.date_label.setText(format_date_divider(self.msg.timestamp))
        self.date_divider.setVisible(show)

    def set_replying(self, on: bool) -> None:
        self.setProperty("replying", on)
        repolish(self)

    def flash(self) -> None:
        self.setProperty("flash", True)
        repolish(self)

        def off():
            try:
                self.setProperty("flash", False)
                repolish(self)
            except RuntimeError:
                pass
        QTimer.singleShot(1500, off)

    # ==================================================================
    # イベント
    # ==================================================================
    def _place_toolbar(self) -> None:
        if self.msg.is_system:
            return
        self.toolbar.adjustSize()
        y = 0 if self.compact else 4
        self.toolbar.move(self.width() - self.toolbar.width() - 16, y)

    def resizeEvent(self, ev):
        super().resizeEvent(ev)
        if not self.msg.is_system:
            self._place_toolbar()

    def enterEvent(self, ev):
        self.setProperty("hovered", True)
        repolish(self)
        if not self.msg.is_system:
            self._place_toolbar()
            self.toolbar.show()
            self.toolbar.raise_()
            if self.compact:
                self.gutter_time.show()
        super().enterEvent(ev)

    def leaveEvent(self, ev):
        self.setProperty("hovered", False)
        repolish(self)
        if not self.msg.is_system:
            self.toolbar.hide()
            self.gutter_time.hide()
        super().leaveEvent(ev)

    def contextMenuEvent(self, ev):
        if self.msg.is_system:
            return
        m = self.msg
        menu = QMenu(self)
        sent = m.send_state == SendState.SENT and not m.is_local
        if sent:
            quick = menu.addMenu("リアクションを付ける")
            for e in QUICK_REACTIONS:
                quick.addAction(e, lambda k=e: self.reaction_toggled.emit(self.msg, k))
            quick.addSeparator()
            quick.addAction("その他…", self._open_picker)
            menu.addAction("返信", lambda: self.reply_requested.emit(self.msg))
        menu.addAction("テキストをコピー", lambda: QApplication.clipboard().setText(self.msg.body))
        if sent:
            menu.addAction("メッセージ ID をコピー", lambda: QApplication.clipboard().setText(self.msg.event_id))
        if self.btn_delete.isVisible() or m.is_local:
            menu.addSeparator()
            menu.addAction("メッセージを削除", lambda: self.delete_requested.emit(self.msg))
        menu.exec(ev.globalPos())

    def _open_picker(self) -> None:
        pos = self.mapToGlobal(QPoint(max(self.width() - 360, 0), self.toolbar.y()))
        self.reaction_picker_requested.emit(self.msg, pos)

    def _on_link(self, href: str) -> None:
        if href.startswith("mention:"):
            self.mention_clicked.emit(href[len("mention:"):])
        else:
            QDesktopServices.openUrl(QUrl(href))

    def _on_note_link(self, href: str) -> None:
        if href == "retry":
            self.retry_requested.emit(self.msg)
        elif href == "discard":
            self.discard_requested.emit(self.msg)

    def _on_reply_click(self) -> None:
        if self.msg.reply_to is not None:
            self.reply_jump_requested.emit(self.msg.reply_to.event_id)
