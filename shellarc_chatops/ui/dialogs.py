"""ダイアログ類 (ログイン / チャンネル作成 / カテゴリー作成 / ロール管理)。"""

from __future__ import annotations

import sys

from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices
from PySide6.QtWidgets import (
    QCheckBox, QColorDialog, QComboBox, QDialog, QFrame, QHBoxLayout, QLabel, QLineEdit,
    QListWidget, QListWidgetItem, QPlainTextEdit, QPushButton, QSpinBox, QStackedWidget, QTabWidget, QVBoxLayout,
    QWidget,
)

from ..chat.bulk_script import BulkScriptError, ChannelSpec, run_script
from ..chat.config import POWER_ADMIN, POWER_DEFAULT, POWER_MODERATOR, SERVER_NAME
from ..chat.formatting import normalize_channel_name
from ..chat.models import MemberInfo, Role, RoleSet, SpaceStructure

from .styles import APP_QSS


def _label(text: str, name: str = "FieldLabel") -> QLabel:
    lab = QLabel(text)
    lab.setObjectName(name)
    return lab


def _buttons(ok_text: str, ok_slot, cancel_slot) -> tuple[QHBoxLayout, QPushButton]:
    row = QHBoxLayout()
    row.addStretch(1)
    cancel = QPushButton("キャンセル")
    cancel.setObjectName("Link")
    cancel.setStyleSheet("color:#dbdee1; padding:8px 16px;")
    cancel.clicked.connect(cancel_slot)
    ok = QPushButton(ok_text)
    ok.setObjectName("Primary")
    ok.setDefault(True)
    ok.clicked.connect(ok_slot)
    row.addWidget(cancel)
    row.addWidget(ok)
    return row, ok


# =============================================================================
# ログイン
# =============================================================================
class LoginPage(QWidget):
    """matrix.org へのログイン画面 (Discord のログインカード風)。"""

    login_password = Signal(str, str, str)   # user, password, space_ref
    login_token = Signal(str, str)           # token, space_ref
    login_browser = Signal(str)              # space_ref
    cancel_browser = Signal()

    def __init__(self, last_space: str = "", ask_space: bool = True, parent=None):
        super().__init__(parent)
        self.setObjectName("LoginPage")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setStyleSheet(APP_QSS)
        card = QWidget()
        card.setFixedWidth(480)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(card, 0, Qt.AlignCenter)
        lay = QVBoxLayout(card)
        lay.setContentsMargins(32, 32, 32, 32)
        lay.setSpacing(8)

        title = _label("おかえりなさい！", "DialogTitle")
        title.setAlignment(Qt.AlignCenter)
        sub = _label(f"{SERVER_NAME} のアカウントでログインしてください", "DialogSub")
        sub.setAlignment(Qt.AlignCenter)
        lay.addWidget(title)
        lay.addWidget(sub)
        lay.addSpacing(12)

        self.mode = QComboBox()
        self.mode.addItems(["ブラウザでログイン (推奨)", "ユーザー名とパスワード", "アクセストークン"])
        self.mode.currentIndexChanged.connect(lambda i: self.stack.setCurrentIndex(i))
        lay.addWidget(_label("ログイン方法"))
        lay.addWidget(self.mode)

        self.stack = QStackedWidget()
        web = QWidget()
        wl = QVBoxLayout(web)
        wl.setContentsMargins(0, 8, 0, 0)
        web_hint = _label("ブラウザに確認コードを入力して承認するとログインします。Google などで登録したアカウントも使えます。\n"
                          "ログアウトするまで、この端末ではログインしたままになります。", "DialogSub")
        web_hint.setWordWrap(True)
        self.auth_info = _label("", "DialogSub")
        self.auth_info.setWordWrap(True)
        self.auth_info.setTextInteractionFlags(Qt.TextSelectableByMouse)
        wl.addWidget(web_hint)
        wl.addWidget(self.auth_info)
        wl.addStretch(1)
        self._waiting_browser = False
        pw = QWidget()
        pl = QVBoxLayout(pw)
        pl.setContentsMargins(0, 8, 0, 0)
        self.user = QLineEdit()
        self.user.setPlaceholderText(f"例: alice または @alice:{SERVER_NAME}")
        self.password = QLineEdit()
        self.password.setEchoMode(QLineEdit.Password)
        pl.addWidget(_label("ユーザー名 *"))
        pl.addWidget(self.user)
        pl.addWidget(_label("パスワード *"))
        pl.addWidget(self.password)
        tk = QWidget()
        tl = QVBoxLayout(tk)
        tl.setContentsMargins(0, 8, 0, 0)
        self.token = QLineEdit()
        self.token.setEchoMode(QLineEdit.Password)
        self.token.setPlaceholderText("syt_...")
        hint = _label("Element の 設定 → ヘルプと概要 → アクセストークン からコピーできます。\n"
                      "Element のトークンは数分で失効することがあります。通常は「ブラウザでログイン」を使ってください。", "DialogSub")
        hint.setWordWrap(True)
        tl.addWidget(_label("アクセストークン *"))
        tl.addWidget(self.token)
        tl.addWidget(hint)
        self.stack.addWidget(web)
        self.stack.addWidget(pw)
        self.stack.addWidget(tk)
        lay.addWidget(self.stack)

        self.space = QLineEdit(last_space)
        self.space.setPlaceholderText("#myserver:matrix.org または !roomid:matrix.org (空欄可)")
        space_hint = _label("参加する「サーバー」(Matrix Space)。空欄なら前回のもの、"
                            "それも無ければ初回のみ自動で 1 つ作成します。", "DialogSub")
        space_hint.setWordWrap(True)
        for w in (_label("サーバー (Space)"), self.space, space_hint):
            lay.addWidget(w)
            w.setVisible(ask_space)     # 利用側アプリが Space を指定しているときは出さない

        self.status = QLabel("")
        self.status.setWordWrap(True)
        self.status.setStyleSheet("color:#f23f43;")
        lay.addWidget(self.status)

        self.button = QPushButton("ログイン")
        self.button.setObjectName("Primary")
        self.button.setAutoDefault(False)
        self.button.setMinimumHeight(44)
        self.button.clicked.connect(self._go)
        lay.addWidget(self.button)
        for edit in (self.user, self.password, self.token, self.space):
            edit.returnPressed.connect(self._go)

    def _go(self) -> None:
        if self._waiting_browser:
            if self.sender() is self.button:
                self.cancel_browser.emit()
            return
        if not self.button.isEnabled():
            return  # ログイン処理中
        space = self.space.text().strip()
        if self.mode.currentIndex() == 0:
            self.set_busy(True)
            self.login_browser.emit(space)
            # 承認を待つ間は、同じボタンで中止できる
            self._waiting_browser = True
            self.mode.setEnabled(False)
            self.button.setEnabled(True)
            self.button.setText("中止")
        elif self.mode.currentIndex() == 1:
            u, p = self.user.text().strip(), self.password.text()
            if not u or not p:
                self.set_error("ユーザー名とパスワードを入力してください")
                return
            self.set_busy(True)
            self.login_password.emit(u, p, space)
        else:
            t = self.token.text().strip()
            if not t:
                self.set_error("アクセストークンを入力してください")
                return
            self.set_busy(True)
            self.login_token.emit(t, space)

    def set_busy(self, busy: bool) -> None:
        self.button.setEnabled(not busy)
        self.button.setText("ログイン中…" if busy else "ログイン")
        self._waiting_browser = False
        self.mode.setEnabled(not busy)
        self.auth_info.setText("")
        if busy:
            self.status.setText("")

    def show_browser_auth(self, url: str, code: str) -> None:
        QDesktopServices.openUrl(QUrl(url))
        self.auth_info.setText(f"開いたページで次の確認コードを入力して承認してください: {code}\n"
                               f"開かない場合はこの URL を開いてください:\n{url}")

    def set_error(self, text: str) -> None:
        self.set_busy(False)
        self.status.setText(text)


# =============================================================================
# チャンネル / カテゴリー作成
# =============================================================================
class CreateChannelDialog(QDialog):
    def __init__(self, structure: SpaceStructure, category_id: str | None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("チャンネルを作成")
        self.setMinimumWidth(460)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 24, 24, 16)
        lay.setSpacing(8)
        lay.addWidget(_label("チャンネルを作成", "DialogTitle"))
        cat_name = next((c.name for c in structure.categories if c.room_id == category_id), None)
        lay.addWidget(_label(f"{cat_name} 内に作成" if cat_name else "テキストチャンネル", "DialogSub"))
        lay.addSpacing(8)

        lay.addWidget(_label("カテゴリー"))
        self.category = QComboBox()
        self.category.addItem("(カテゴリーなし)", None)
        for c in structure.categories:
            self.category.addItem(c.name, c.room_id)
        idx = self.category.findData(category_id)
        self.category.setCurrentIndex(max(idx, 0))
        lay.addWidget(self.category)

        lay.addWidget(_label("チャンネル名"))
        row = QHBoxLayout()
        hash_ = QLabel("#")
        hash_.setStyleSheet("color:#949ba4; font-size:20px;")
        self.name = QLineEdit()
        self.name.setPlaceholderText("新しいチャンネル")
        row.addWidget(hash_)
        row.addWidget(self.name, 1)
        lay.addLayout(row)
        self.preview = _label("", "DialogSub")
        lay.addWidget(self.preview)

        lay.addWidget(_label("トピック (任意)"))
        self.topic = QLineEdit()
        lay.addWidget(self.topic)

        lay.addWidget(_label("channel_pivot (任意)"))
        self.pivot = QLineEdit()
        self.pivot.setPlaceholderText("例: project-42")
        lay.addWidget(self.pivot)
        pivot_hint = _label("連携するアプリがこのチャンネルを見分けるための値です。"
                            "チャンネルの参加者全員に共有されます。", "DialogSub")
        pivot_hint.setWordWrap(True)
        lay.addWidget(pivot_hint)
        lay.addSpacing(12)
        btns, self.ok = _buttons("チャンネルを作成", self.accept, self.reject)
        lay.addLayout(btns)
        self.name.textChanged.connect(self._update)
        self._update()

    def _update(self) -> None:
        n = normalize_channel_name(self.name.text())
        self.ok.setEnabled(bool(n))
        self.preview.setText(f"作成されるチャンネル: #{n}" if n else "")

    def values(self) -> tuple[str, str, str | None, str]:
        """(名前, トピック, カテゴリー ID, channel_pivot)"""
        return (normalize_channel_name(self.name.text()), self.topic.text().strip(),
                self.category.currentData(), self.pivot.text().strip())


class _CodeEdit(QPlainTextEdit):
    """Tab で空白 4 つ、Enter で字下げを引き継ぐ入力欄。"""

    def keyPressEvent(self, e):
        if e.key() == Qt.Key_Tab:
            self.insertPlainText("    ")
        elif e.key() in (Qt.Key_Return, Qt.Key_Enter):
            cur = self.textCursor()
            line = cur.block().text()[:cur.positionInBlock()]
            indent = line[:len(line) - len(line.lstrip())]
            self.insertPlainText("\n" + indent + ("    " if line.rstrip().endswith(":") else ""))
        else:
            super().keyPressEvent(e)


class BulkCreateDialog(QDialog):
    """Python でチャンネルを一括作成する。実行結果を確認してから作成する。"""

    SAMPLE = '''for i in range(1, 101):
    make_channel(display=f"channel{i}", pivot=f"pivot_{i}")
'''

    def __init__(self, structure: SpaceStructure, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Python で一括作成")
        self.resize(680, 620)
        self._structure = structure
        self._items: list[tuple[str, str, str | None, str]] = []
        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 24, 24, 16)
        lay.setSpacing(8)
        lay.addWidget(_label("Python で一括作成", "DialogTitle"))
        hint = _label('make_channel(display, pivot="", topic="", category=None) を呼んだ分だけ作成します。'
                      "category には既存のカテゴリー名を指定できます。\n"
                      "※ 入力したコードはこの PC でそのまま実行されます。信頼できないコードを貼り付けないでください。",
                      "DialogSub")
        hint.setWordWrap(True)
        lay.addWidget(hint)

        lay.addWidget(_label("カテゴリー (category を省略したとき)"))
        self.category = QComboBox()
        self.category.addItem("(カテゴリーなし)", None)
        for c in structure.categories:
            self.category.addItem(c.name, c.room_id)
        self.category.currentIndexChanged.connect(self._invalidate)
        lay.addWidget(self.category)

        self.code = _CodeEdit(self.SAMPLE)
        mono = {"darwin": "Menlo", "win32": "Consolas"}.get(sys.platform, "monospace")
        self.code.setStyleSheet("QPlainTextEdit { background:#1e1f22; border:none; border-radius:4px;"
                                f" padding:8px; font-family:'{mono}'; font-size:13px; }}")
        self.code.textChanged.connect(self._invalidate)
        lay.addWidget(self.code, 3)

        row = QHBoxLayout()
        self.status = QLabel()
        self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.PlainText)
        self.run = QPushButton("実行して確認")
        self.run.setAutoDefault(False)
        self.run.clicked.connect(self._run)
        row.addWidget(self.status, 1)
        row.addWidget(self.run, 0, Qt.AlignTop)
        lay.addLayout(row)
        self.preview = QListWidget()
        lay.addWidget(self.preview, 2)
        btns, self.ok = _buttons("作成", self.accept, self.reject)
        lay.addLayout(btns)
        self._invalidate()

    def _set_status(self, text: str, color: str = "#949ba4") -> None:
        self.status.setText(text)
        self.status.setStyleSheet(f"color:{color};")

    def _invalidate(self, *_args) -> None:
        """コードを変えたら、もう一度確認するまで作成できないようにする。"""
        self._items = []
        self.preview.clear()
        self.ok.setText("作成")
        self.ok.setEnabled(False)
        self._set_status("「実行して確認」を押すと、作成されるチャンネルを表示します (まだ作成されません)。")

    def _resolve(self, spec: ChannelSpec) -> str | None:
        if spec.category is None:
            return self.category.currentData()
        for c in self._structure.categories:
            if c.name == spec.category:
                return c.room_id
        raise BulkScriptError(f"カテゴリー「{spec.category}」がありません")

    def _run(self) -> None:
        self._invalidate()
        try:
            specs = run_script(self.code.toPlainText())
            items = [(s.name, s.topic, self._resolve(s), s.pivot) for s in specs]
        except BulkScriptError as e:
            self._set_status(str(e), "#f23f43")
            return
        names = {c.room_id: c.name for c in self._structure.categories}
        used = {(ch.category_id, ch.name) for ch in self._structure.all_channels()}
        dup = 0
        for name, _topic, cat, pivot in items:
            is_dup = (cat, name) in used
            used.add((cat, name))
            dup += is_dup
            it = QListWidgetItem(("⚠ " if is_dup else "") + f"{names.get(cat, '(カテゴリーなし)')} / #{name}"
                                 + (f"    pivot: {pivot}" if pivot else ""))
            if is_dup:
                it.setForeground(QColor("#f0b232"))
            self.preview.addItem(it)
        self._items = items
        self.ok.setText(f"{len(items)} 件を作成")
        self.ok.setEnabled(True)
        if dup:
            self._set_status(f"{len(items)} 件のうち {dup} 件は、同じ場所に同じ名前のチャンネルがあります (⚠)。", "#f0b232")
        else:
            self._set_status(f"{len(items)} 件を作成します。内容を確認してください。")

    def values(self) -> list[tuple[str, str, str | None, str]]:
        """[(名前, トピック, カテゴリー ID, channel_pivot), ...]"""
        return self._items


class ChannelPivotDialog(QDialog):
    """既存チャンネルの channel_pivot を書き換える。"""

    def __init__(self, channel_name: str, current: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle("channel_pivot を設定")
        self.setMinimumWidth(460)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 24, 24, 16)
        lay.setSpacing(8)
        lay.addWidget(_label("channel_pivot を設定", "DialogTitle"))
        sub = _label(f"#{channel_name}", "DialogSub")
        sub.setTextFormat(Qt.PlainText)
        lay.addWidget(sub)
        lay.addSpacing(8)
        lay.addWidget(_label("channel_pivot"))
        self.pivot = QLineEdit(current)
        self.pivot.setPlaceholderText("例: project-42")
        self.pivot.selectAll()
        lay.addWidget(self.pivot)
        hint = _label("連携するアプリがこのチャンネルを見分けるための値です。"
                      "チャンネルの参加者全員に共有されます。空欄にすると未設定に戻ります。", "DialogSub")
        hint.setWordWrap(True)
        lay.addWidget(hint)
        lay.addSpacing(12)
        btns, _ = _buttons("変更を保存", self.accept, self.reject)
        lay.addLayout(btns)
        self.pivot.setFocus()

    def value(self) -> str:
        return self.pivot.text().strip()


class CreateCategoryDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("カテゴリーを作成")
        self.setMinimumWidth(420)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 24, 24, 16)
        lay.setSpacing(8)
        lay.addWidget(_label("カテゴリーを作成", "DialogTitle"))
        lay.addSpacing(8)
        lay.addWidget(_label("カテゴリー名"))
        self.name = QLineEdit()
        self.name.setPlaceholderText("新しいカテゴリー")
        lay.addWidget(self.name)
        lay.addSpacing(12)
        btns, self.ok = _buttons("カテゴリーを作成", self.accept, self.reject)
        lay.addLayout(btns)
        self.name.textChanged.connect(lambda t: self.ok.setEnabled(bool(t.strip())))
        self.ok.setEnabled(False)

    def value(self) -> str:
        return self.name.text().strip()


# =============================================================================
# ロール管理
# =============================================================================
_PRESETS = [("一般メンバー (0)", POWER_DEFAULT), ("モデレーター (50)", POWER_MODERATOR),
            ("管理者 (100)", POWER_ADMIN), ("カスタム", None)]


class RoleManagerDialog(QDialog):
    """ロールの作成・編集・削除・並べ替え・メンバーへの割り当て。

    保存すると Space の state `org.chatops.roles` が更新され、
    割り当てに応じて各チャンネルの Power Level も更新されます。
    """

    def __init__(self, roles: RoleSet, members: list[MemberInfo], my_user_id: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle("ロールの管理")
        self.resize(780, 540)
        self.roles = roles.copy()
        self.members = members
        self.my_user_id = my_user_id
        self._current: Role | None = None
        self._loading = False

        root = QVBoxLayout(self)
        root.setContentsMargins(20, 20, 20, 16)
        root.addWidget(_label("ロール", "DialogTitle"))
        root.addWidget(_label("ロールでメンバーの名前の色・メンション・権限 (Power Level) を管理します。"
                              "上にあるロールほど優先され、名前の色に使われます。", "DialogSub"))
        body = QHBoxLayout()
        root.addLayout(body, 1)

        # ---- 左: ロール一覧 ----
        left = QVBoxLayout()
        self.list = QListWidget()
        self.list.setFixedWidth(220)
        self.list.currentRowChanged.connect(self._select)
        add = QPushButton("＋ ロールを作成")
        add.setObjectName("Primary")
        add.clicked.connect(self._add_role)
        move = QHBoxLayout()
        up, down = QPushButton("▲"), QPushButton("▼")
        up.setToolTip("優先順位を上げる")
        down.setToolTip("優先順位を下げる")
        up.clicked.connect(lambda: self._move(-1))
        down.clicked.connect(lambda: self._move(1))
        move.addWidget(up)
        move.addWidget(down)
        left.addWidget(add)
        left.addWidget(self.list, 1)
        left.addLayout(move)
        body.addLayout(left)

        # ---- 右: 編集 ----
        self.editor = QTabWidget()
        disp = QWidget()
        dl = QVBoxLayout(disp)
        dl.addWidget(_label("ロール名 *"))
        self.name = QLineEdit()
        self.name.textEdited.connect(self._on_name)
        dl.addWidget(self.name)
        dl.addWidget(_label("ロールの色"))
        crow = QHBoxLayout()
        self.color_btn = QPushButton()
        self.color_btn.setFixedSize(64, 32)
        self.color_btn.clicked.connect(self._pick_color)
        self.color_text = QLabel()
        crow.addWidget(self.color_btn)
        crow.addWidget(self.color_text)
        crow.addStretch(1)
        dl.addLayout(crow)
        self.mentionable = QCheckBox("誰でもこのロールを @メンション できるようにする")
        self.mentionable.toggled.connect(self._on_mentionable)
        dl.addWidget(self.mentionable)
        dl.addWidget(_label("権限 (Matrix Power Level)"))
        prow = QHBoxLayout()
        self.preset = QComboBox()
        for label, _ in _PRESETS:
            self.preset.addItem(label)
        self.preset.currentIndexChanged.connect(self._on_preset)
        self.power = QSpinBox()
        self.power.setRange(0, 100)
        self.power.valueChanged.connect(self._on_power)
        prow.addWidget(self.preset, 1)
        prow.addWidget(self.power)
        dl.addLayout(prow)
        phint = _label("50 以上: チャンネル/カテゴリー作成・メッセージ削除・ロール管理が可能\n"
                       "100: 管理者 (すべての権限)\n"
                       "※ 自分自身の権限と、自分以上の権限を持つ人は変更されません。", "DialogSub")
        phint.setWordWrap(True)
        dl.addWidget(phint)
        dl.addStretch(1)
        self.delete_btn = QPushButton("ロールを削除")
        self.delete_btn.setObjectName("Danger")
        self.delete_btn.clicked.connect(self._delete_role)
        dl.addWidget(self.delete_btn, 0, Qt.AlignLeft)
        self.editor.addTab(disp, "表示・権限")

        mem = QWidget()
        ml = QVBoxLayout(mem)
        self.member_filter = QLineEdit()
        self.member_filter.setPlaceholderText("メンバーを検索")
        self.member_filter.textChanged.connect(self._filter_members)
        self.member_list = QListWidget()
        self.member_list.itemChanged.connect(self._on_member_toggled)
        ml.addWidget(self.member_filter)
        ml.addWidget(self.member_list, 1)
        self.editor.addTab(mem, "メンバーの管理")
        body.addWidget(self.editor, 1)

        self.empty = QLabel("左の「＋ ロールを作成」からロールを追加してください")
        self.empty.setAlignment(Qt.AlignCenter)
        self.empty.setStyleSheet("color:#949ba4;")
        body.addWidget(self.empty, 1)

        line = QFrame()
        line.setFixedHeight(1)
        line.setStyleSheet("background:#1e1f22;")
        root.addWidget(line)
        btns, _ = _buttons("変更を保存", self.accept, self.reject)
        root.addLayout(btns)

        self._refresh_list()
        if self.roles.roles:
            self.list.setCurrentRow(0)
        else:
            self._select(-1)

    # ---- 一覧 ----
    def _refresh_list(self, keep: int | None = None) -> None:
        self.list.blockSignals(True)
        self.list.clear()
        for r in self.roles.roles:
            n = len(self.roles.users_with_role(r.role_id))
            it = QListWidgetItem(f"●  {r.name}   ({n})")
            it.setForeground(QColor(r.color))
            self.list.addItem(it)
        self.list.blockSignals(False)
        if keep is not None and 0 <= keep < self.list.count():
            self.list.setCurrentRow(keep)

    def _update_item(self, row: int) -> None:
        """一覧を作り直さずに 1 行だけ更新する (名前入力中のカーソル位置を保つため)。"""
        it = self.list.item(row)
        if it is None or not (0 <= row < len(self.roles.roles)):
            return
        r = self.roles.roles[row]
        it.setText(f"●  {r.name}   ({len(self.roles.users_with_role(r.role_id))})")
        it.setForeground(QColor(r.color))

    def _select(self, row: int) -> None:
        has = 0 <= row < len(self.roles.roles)
        self.editor.setVisible(has)
        self.empty.setVisible(not has)
        if not has:
            self._current = None
            return
        self._current = self.roles.roles[row]
        r = self._current
        self._loading = True
        self.name.setText(r.name)
        self._set_color(r.color)
        self.mentionable.setChecked(r.mentionable)
        self.power.setValue(r.power_level)
        idx = next((i for i, (_, v) in enumerate(_PRESETS) if v == r.power_level), len(_PRESETS) - 1)
        self.preset.setCurrentIndex(idx)
        self._loading = False
        self._fill_members()

    def _add_role(self) -> None:
        r = Role(role_id=Role.new_id(), name="新しいロール", color="#99aab5", power_level=0)
        self.roles.roles.append(r)
        self._refresh_list(len(self.roles.roles) - 1)
        self.name.setFocus()
        self.name.selectAll()

    def _delete_role(self) -> None:
        if self._current is None:
            return
        rid = self._current.role_id
        self.roles.roles = [r for r in self.roles.roles if r.role_id != rid]
        for uid in list(self.roles.assignments):
            self.roles.assignments[uid] = [x for x in self.roles.assignments[uid] if x != rid]
            if not self.roles.assignments[uid]:
                del self.roles.assignments[uid]
        self._refresh_list(0)
        if not self.roles.roles:
            self._select(-1)

    def _move(self, d: int) -> None:
        row = self.list.currentRow()
        new = row + d
        if not (0 <= row < len(self.roles.roles)) or not (0 <= new < len(self.roles.roles)):
            return
        rs = self.roles.roles
        rs[row], rs[new] = rs[new], rs[row]
        self._refresh_list(new)

    # ---- 編集 ----
    def _on_name(self, text: str) -> None:
        if self._current is not None and text.strip():
            self._current.name = text.strip()
            self._update_item(self.list.currentRow())

    def _set_color(self, color: str) -> None:
        self.color_btn.setStyleSheet(f"background:{color}; border-radius:4px;")
        self.color_text.setText(color)

    def _pick_color(self) -> None:
        if self._current is None:
            return
        c = QColorDialog.getColor(QColor(self._current.color), self, "ロールの色")
        if c.isValid():
            self._current.color = c.name()
            self._set_color(c.name())
            self._update_item(self.list.currentRow())

    def _on_mentionable(self, on: bool) -> None:
        if self._current is not None and not self._loading:
            self._current.mentionable = on

    def _on_preset(self, idx: int) -> None:
        if self._loading:
            return
        v = _PRESETS[idx][1]
        if v is not None:
            self.power.setValue(v)

    def _on_power(self, v: int) -> None:
        if self._current is not None and not self._loading:
            self._current.power_level = v

    # ---- メンバー ----
    def _fill_members(self) -> None:
        self.member_list.blockSignals(True)
        self.member_list.clear()
        if self._current is not None:
            for m in self.members:
                it = QListWidgetItem(f"{m.display_name}    {m.user_id}" + ("  (あなた)" if m.user_id == self.my_user_id else ""))
                it.setData(Qt.UserRole, m.user_id)
                it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
                has = self._current.role_id in self.roles.assignments.get(m.user_id, [])
                it.setCheckState(Qt.Checked if has else Qt.Unchecked)
                self.member_list.addItem(it)
        self.member_list.blockSignals(False)
        self._filter_members(self.member_filter.text())

    def _filter_members(self, q: str) -> None:
        q = q.lower()
        for i in range(self.member_list.count()):
            it = self.member_list.item(i)
            it.setHidden(bool(q) and q not in it.text().lower())

    def _on_member_toggled(self, it: QListWidgetItem) -> None:
        if self._current is None:
            return
        uid = it.data(Qt.UserRole)
        rid = self._current.role_id
        lst = self.roles.assignments.setdefault(uid, [])
        if it.checkState() == Qt.Checked and rid not in lst:
            lst.append(rid)
        elif it.checkState() != Qt.Checked and rid in lst:
            lst.remove(rid)
        if not lst:
            self.roles.assignments.pop(uid, None)
        self._update_item(self.list.currentRow())

    def result_roles(self) -> RoleSet:
        return self.roles
