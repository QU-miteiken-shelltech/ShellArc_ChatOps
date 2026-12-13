"""一括作成用の Python スクリプトを実行し、作成するチャンネルの一覧を得る。

スクリプトは通常の Python としてこのプロセスで実行されます (サンドボックスではありません)。
make_channel() は一覧に加えるだけで、ここではサーバーに何も送りません。
"""

from __future__ import annotations

import sys
import time
import traceback
from dataclasses import dataclass

from .formatting import normalize_channel_name

MAX_CHANNELS = 500
TIMEOUT_SEC = 5.0
_FILENAME = "<script>"
_SMART_QUOTES = str.maketrans({"“": '"', "”": '"', "‘": "'", "’": "'"})


@dataclass
class ChannelSpec:
    name: str
    pivot: str = ""
    topic: str = ""
    category: str | None = None     # カテゴリー名 (None = 画面で選んだもの)


class BulkScriptError(Exception):
    """スクリプトの誤り。メッセージはそのまま画面に表示できる。"""


class _Timeout(BaseException):
    """スクリプト内の except Exception で握りつぶされないよう BaseException にする。"""


def _compile(code: str):
    try:
        return compile(code, _FILENAME, "exec")
    except (SyntaxError, ValueError) as first:
        fixed = code.translate(_SMART_QUOTES)   # 文書から貼り付けた “ ” を直して試す
        if fixed != code:
            try:
                return compile(fixed, _FILENAME, "exec")
            except (SyntaxError, ValueError):
                pass
        line = getattr(first, "lineno", None)
        raise BulkScriptError((f"{line} 行目: " if line else "") + f"文法エラー: {getattr(first, 'msg', first)}") \
            from None


def run_script(code: str, timeout: float = TIMEOUT_SEC) -> list[ChannelSpec]:
    compiled = _compile(code)
    specs: list[ChannelSpec] = []

    def make_channel(display: str, pivot: str = "", topic: str = "", category: str | None = None) -> None:
        for label, value in (("display", display), ("pivot", pivot), ("topic", topic)):
            if not isinstance(value, str):
                raise TypeError(f"{label} は文字列で指定してください")
        if category is not None and not isinstance(category, str):
            raise TypeError("category はカテゴリー名の文字列で指定してください")
        name = normalize_channel_name(display)
        if not name:
            raise ValueError("display が空です")
        if len(specs) >= MAX_CHANNELS:
            raise ValueError(f"一度に作成できるのは {MAX_CHANNELS} 件までです")
        specs.append(ChannelSpec(name, pivot.strip(), topic.strip(), category))

    def no_input(*_args):
        raise RuntimeError("input() は使えません")

    deadline = time.monotonic() + timeout

    def trace(_frame, _event, _arg):
        if time.monotonic() > deadline:
            raise _Timeout
        return trace

    previous = sys.gettrace()
    sys.settrace(trace)     # 無限ループで画面が固まらないようにする
    try:
        exec(compiled, {"__name__": "__bulk__", "make_channel": make_channel, "input": no_input})
    except _Timeout:
        raise BulkScriptError(f"{timeout:g} 秒以内に終わりませんでした (無限ループの可能性があります)") from None
    except (Exception, SystemExit) as e:
        lines = [f.lineno for f in traceback.extract_tb(e.__traceback__) if f.filename == _FILENAME]
        raise BulkScriptError((f"{lines[-1]} 行目: " if lines else "") + f"{type(e).__name__}: {e}") from None
    finally:
        sys.settrace(previous)
    if not specs:
        raise BulkScriptError("make_channel() が一度も呼ばれていません")
    return specs
