"""画像サムネイルの取得とキャッシュ (UI スレッド側)。"""

from __future__ import annotations

from collections import OrderedDict
from typing import Callable

from PySide6.QtCore import QObject
from PySide6.QtGui import QImage

from .matrix_backend import MatrixBackend

ImageCallback = Callable[[QImage | None], None]


class MediaCache(QObject):
    MAX_ITEMS = 200

    def __init__(self, backend: MatrixBackend, parent=None):
        super().__init__(parent)
        self.backend = backend
        self._images: OrderedDict[str, QImage] = OrderedDict()
        self._waiting: dict[str, list[ImageCallback]] = {}
        backend.media_ready.connect(self._on_ready)
        backend.media_failed.connect(self._on_failed)

    def request(self, mxc: str, callback: ImageCallback, thumb: tuple[int, int] | None = (800, 600)) -> None:
        if not mxc:
            callback(None)
            return
        key = f"{mxc}|{thumb[0]}x{thumb[1]}" if thumb else mxc
        img = self._images.get(key)
        if img is not None:
            self._images.move_to_end(key)
            callback(img)
            return
        first = key not in self._waiting
        self._waiting.setdefault(key, []).append(callback)
        if first:
            self.backend.fetch_media(key, mxc, thumb)

    def _on_ready(self, key: str, data: bytes) -> None:
        img = QImage.fromData(data)
        if img.isNull():
            self._on_failed(key, "画像を読み込めません")
            return
        self._images[key] = img
        while len(self._images) > self.MAX_ITEMS:
            self._images.popitem(last=False)
        for cb in self._waiting.pop(key, []):
            _safe(cb, img)

    def _on_failed(self, key: str, _err: str) -> None:
        for cb in self._waiting.pop(key, []):
            _safe(cb, None)


def _safe(cb: ImageCallback, img: QImage | None) -> None:
    try:
        cb(img)
    except RuntimeError:
        pass  # 受け取り側ウィジェットが既に破棄されている
