"""UI 共通部品 (アバター・フローレイアウト・日時/サイズ表記)。"""

from __future__ import annotations

from datetime import datetime, timedelta

from PySide6.QtCore import QPoint, QRect, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPixmap
from PySide6.QtWidgets import QLabel, QLayout, QSizePolicy, QWidget, QWidgetItem

from .styles import avatar_color


class Avatar(QWidget):
    """色付き円 + イニシャルのアバター (画像アバターの読み込みは省略)。"""

    def __init__(self, size: int = 40, parent=None):
        super().__init__(parent)
        self._size = size
        self._color = QColor("#5865f2")
        self._text = "?"
        self._pixmap: QPixmap | None = None
        self.setFixedSize(size, size)

    def set_user(self, user_id: str, name: str, color: str | None = None) -> None:
        self._color = QColor(color or avatar_color(user_id or name))
        stripped = (name or user_id or "?").lstrip("@")
        self._text = stripped[:1].upper() if stripped else "?"
        self.update()

    def set_pixmap(self, pm: QPixmap | None) -> None:
        self._pixmap = pm
        self.update()

    def paintEvent(self, _ev):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        path = QPainterPath()
        path.addEllipse(0, 0, self._size, self._size)
        p.setClipPath(path)
        if self._pixmap is not None:
            p.drawPixmap(self.rect(), self._pixmap)
            return
        p.fillRect(self.rect(), self._color)
        p.setPen(QColor("white"))
        f = QFont(self.font())
        f.setPixelSize(int(self._size * 0.42))
        f.setBold(True)
        p.setFont(f)
        p.drawText(self.rect(), Qt.AlignCenter, self._text)


class ClickableLabel(QLabel):
    """クリックで clicked シグナルを出す QLabel。"""

    clicked = Signal()

    def mouseReleaseEvent(self, ev):
        if ev.button() == Qt.LeftButton and self.rect().contains(ev.position().toPoint()):
            self.clicked.emit()
        super().mouseReleaseEvent(ev)


class FlowLayout(QLayout):
    """折り返しレイアウト (リアクション列などに使用)。Qt 公式サンプルの移植。"""

    def __init__(self, parent=None, spacing: int = 4):
        super().__init__(parent)
        self._items: list = []
        self._spacing = spacing
        self.setContentsMargins(0, 0, 0, 0)

    def addItem(self, item):
        self._items.append(item)

    def addWidget(self, w):  # noqa: N802
        self.addChildWidget(w)
        self.addItem(QWidgetItem(w))

    def count(self):
        return len(self._items)

    def itemAt(self, i):
        return self._items[i] if 0 <= i < len(self._items) else None

    def takeAt(self, i):
        return self._items.pop(i) if 0 <= i < len(self._items) else None

    def expandingDirections(self):
        return Qt.Orientation(0)

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, width):
        return self._do_layout(QRect(0, 0, width, 0), True)

    def setGeometry(self, rect):
        super().setGeometry(rect)
        self._do_layout(rect, False)

    def sizeHint(self):
        return self.minimumSize()

    def minimumSize(self):
        s = QSize()
        for it in self._items:
            s = s.expandedTo(it.minimumSize())
        m = self.contentsMargins()
        return s + QSize(m.left() + m.right(), m.top() + m.bottom())

    def _do_layout(self, rect: QRect, test: bool) -> int:
        x, y, line_h = rect.x(), rect.y(), 0
        for it in self._items:
            hint = it.sizeHint()
            nx = x + hint.width() + self._spacing
            if nx - self._spacing > rect.right() and line_h > 0:
                x = rect.x()
                y = y + line_h + self._spacing
                nx = x + hint.width() + self._spacing
                line_h = 0
            if not test:
                it.setGeometry(QRect(QPoint(x, y), hint))
            x = nx
            line_h = max(line_h, hint.height())
        return y + line_h - rect.y()


def clear_layout(layout: QLayout) -> None:
    while layout.count():
        item = layout.takeAt(0)
        w = item.widget()
        if w is not None:
            w.setParent(None)
            w.deleteLater()
        elif item.layout() is not None:
            clear_layout(item.layout())


def expanding_h(w: QWidget) -> QWidget:
    w.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
    return w


# ---- 表記 -------------------------------------------------------------------
def format_size(n: int) -> str:
    size = float(n)
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.2f} {unit}"
        size /= 1024
    return f"{n} B"


def format_timestamp(ms: int) -> str:
    dt = datetime.fromtimestamp(ms / 1000)
    today = datetime.now().date()
    if dt.date() == today:
        return f"今日 {dt:%H:%M}"
    if dt.date() == today - timedelta(days=1):
        return f"昨日 {dt:%H:%M}"
    return f"{dt:%Y/%m/%d %H:%M}"


def format_clock(ms: int) -> str:
    return f"{datetime.fromtimestamp(ms / 1000):%H:%M}"


def format_date_divider(ms: int) -> str:
    dt = datetime.fromtimestamp(ms / 1000)
    return f"{dt.year}年{dt.month}月{dt.day}日"


def same_day(a_ms: int, b_ms: int) -> bool:
    return datetime.fromtimestamp(a_ms / 1000).date() == datetime.fromtimestamp(b_ms / 1000).date()
