"""簡易絵文字ピッカー (リアクション追加・入力欄への挿入に使用)。"""

from __future__ import annotations

from PySide6.QtCore import QPoint, Qt, Signal
from PySide6.QtWidgets import (
    QFrame, QGridLayout, QLineEdit, QScrollArea, QToolButton, QVBoxLayout, QWidget,
)

# (絵文字, 検索用キーワード)
EMOJIS: list[tuple[str, str]] = [
    ("👍", "thumbsup いいね good"), ("👎", "thumbsdown"), ("❤️", "heart ハート"), ("😂", "joy 笑"),
    ("🤣", "rofl"), ("😊", "blush"), ("😍", "heart_eyes"), ("🥰", "love"), ("😎", "cool"),
    ("🤔", "thinking 考え"), ("😮", "open_mouth 驚"), ("😢", "cry 泣"), ("😭", "sob"),
    ("😡", "angry 怒"), ("🙏", "pray お願い 感謝"), ("👏", "clap 拍手"), ("🙌", "raised_hands"),
    ("🎉", "tada おめでとう"), ("🔥", "fire 炎"), ("✨", "sparkles"), ("💯", "100"),
    ("✅", "check ok 完了"), ("❌", "x ng"), ("⭕", "o"), ("⚠️", "warning 注意"), ("👀", "eyes 見"),
    ("🚀", "rocket"), ("💡", "bulb アイデア"), ("📌", "pin"), ("📎", "paperclip"), ("🐛", "bug バグ"),
    ("🛠️", "tools"), ("⏳", "hourglass 待"), ("☕", "coffee"), ("🍣", "sushi"), ("🍺", "beer"),
    ("😀", "grinning"), ("😃", "smiley"), ("😄", "smile"), ("😁", "grin"), ("😅", "sweat_smile"),
    ("😆", "laughing"), ("😉", "wink"), ("😋", "yum"), ("😇", "innocent"), ("🙂", "slight_smile"),
    ("🙃", "upside_down"), ("😐", "neutral"), ("😑", "expressionless"), ("😶", "no_mouth"),
    ("🙄", "rolling_eyes"), ("😏", "smirk"), ("😴", "sleeping"), ("🤯", "exploding_head"),
    ("🥺", "pleading"), ("😱", "scream"), ("🤗", "hug"), ("🤝", "handshake"), ("👋", "wave"),
    ("✌️", "v peace"), ("🤞", "crossed_fingers"), ("👌", "ok_hand"), ("💪", "muscle"),
    ("🫡", "salute 了解"), ("🙇", "bow"), ("🐱", "cat 猫"), ("🐶", "dog 犬"), ("🌸", "sakura 桜"),
    ("⭐", "star 星"), ("🌙", "moon"), ("☀️", "sun"), ("🌈", "rainbow"), ("🎵", "music"),
    ("💬", "speech"), ("❓", "question"), ("❗", "exclamation"), ("➕", "plus"), ("🆗", "ok"),
]

QUICK_REACTIONS = ["👍", "❤️", "😂", "😮", "😢", "🎉"]


class EmojiPicker(QFrame):
    emoji_selected = Signal(str)
    COLS = 8

    def __init__(self, parent=None):
        super().__init__(parent, Qt.Popup)
        self.setObjectName("EmojiPicker")
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.setFixedSize(8 * 40 + 30, 320)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(8, 8, 8, 8)
        self.search = QLineEdit()
        self.search.setPlaceholderText("絵文字を検索")
        self.search.textChanged.connect(self._rebuild)
        lay.addWidget(self.search)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        self._grid_host = QWidget()
        self._grid = QGridLayout(self._grid_host)
        self._grid.setSpacing(2)
        self._grid.setContentsMargins(0, 0, 0, 0)
        scroll.setWidget(self._grid_host)
        lay.addWidget(scroll)
        self._rebuild("")

    def _rebuild(self, query: str) -> None:
        while self._grid.count():
            w = self._grid.takeAt(0).widget()
            if w:
                w.deleteLater()
        q = query.strip().lower()
        items = [e for e, kw in EMOJIS if not q or q in kw.lower() or q == e]
        for i, e in enumerate(items):
            b = QToolButton()
            b.setObjectName("EmojiButton")
            b.setText(e)
            b.setFixedSize(38, 38)
            b.clicked.connect(lambda _=False, em=e: self._pick(em))
            self._grid.addWidget(b, i // self.COLS, i % self.COLS)
        self._grid.setRowStretch(len(items) // self.COLS + 1, 1)

    def _pick(self, e: str) -> None:
        self.emoji_selected.emit(e)
        self.close()

    def popup_at(self, global_pos: QPoint) -> None:
        screen = self.screen().availableGeometry() if self.screen() else None
        x, y = global_pos.x(), global_pos.y() - self.height()
        if screen is not None:
            x = max(screen.left(), min(x, screen.right() - self.width()))
            y = max(screen.top(), min(y, screen.bottom() - self.height()))
        self.move(x, y)
        self.show()
        self.search.setFocus()
