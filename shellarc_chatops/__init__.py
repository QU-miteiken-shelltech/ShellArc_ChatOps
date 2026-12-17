"""ShellArc ChatOps : 他の PySide6 アプリに埋め込める Matrix チャットウィジェット。

    from shellarc_chatops import ChatOpsWidget

公開 API は ChatOpsWidget だけです。利用側アプリとのデータのやり取りは、
各チャンネルが持つ文字列属性 channel_pivot と、読み取り専用の chat_history() で行います。
chat / ui サブパッケージは内部実装です。
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .widget import ChatOpsWidget

__all__ = ["ChatOpsWidget"]


def __getattr__(name: str):
    # Qt の GUI 部分は実際に使うときに読み込む
    if name == "ChatOpsWidget":
        from .widget import ChatOpsWidget
        return ChatOpsWidget
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
