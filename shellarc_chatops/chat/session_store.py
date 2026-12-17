"""ログインセッションの保存・復元。

注意: アクセストークンと refresh_token は平文 JSON で保存されます (ファイル権限 600)。
共有 PC で使う場合は終了時に「ログアウト」してください。
"""

from __future__ import annotations

import json
import os
import tempfile
import threading
from dataclasses import MISSING, asdict, dataclass

from .config import CONFIG_DIR, SESSION_FILE


@dataclass
class Session:
    homeserver: str
    user_id: str
    device_id: str
    access_token: str
    space_id: str = ""
    last_room_id: str = ""
    # 以下はブラウザログインのときだけ使う (アクセストークンの更新用)
    refresh_token: str = ""
    client_id: str = ""
    token_endpoint: str = ""
    revocation_endpoint: str = ""
    expires_at: float = 0       # アクセストークンの期限 (UNIX 秒)


# UI スレッドと通信スレッドの両方から書くので、読み込み→保存の間を直列にする
_lock = threading.RLock()


def load_session() -> Session | None:
    try:
        data = json.loads(SESSION_FILE.read_text(encoding="utf-8"))
        return Session(**{k: data.get(k, f.default if f.default is not MISSING else "")
                          for k, f in Session.__dataclass_fields__.items()})
    except (OSError, ValueError, TypeError):
        return None


def save_session(session: Session) -> None:
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(asdict(session), ensure_ascii=False, indent=2)
    # refresh_token は一度しか使えないので、書き込み途中で終了しても壊れないように置き換える
    with _lock:
        fd, tmp = tempfile.mkstemp(dir=SESSION_FILE.parent, suffix=".tmp")    # 権限 600 で作られる
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(payload)
        os.replace(tmp, SESSION_FILE)


def update_session(**changes) -> None:
    with _lock:
        s = load_session()
        if s is None:
            return
        for k, v in changes.items():
            if hasattr(s, k):
                setattr(s, k, v)
        save_session(s)


def clear_session() -> None:
    try:
        SESSION_FILE.unlink()
    except OSError:
        pass
