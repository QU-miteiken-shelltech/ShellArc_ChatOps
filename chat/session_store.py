"""ログインセッションの保存・復元。

注意: アクセストークンは平文 JSON で保存されます (ファイル権限 600)。
共有 PC で使う場合は終了時に「ログアウト」してください。
"""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass

from .config import CONFIG_DIR, SESSION_FILE


@dataclass
class Session:
    homeserver: str
    user_id: str
    device_id: str
    access_token: str
    space_id: str = ""
    last_room_id: str = ""


def load_session() -> Session | None:
    try:
        data = json.loads(SESSION_FILE.read_text(encoding="utf-8"))
        return Session(**{k: data.get(k, "") for k in Session.__dataclass_fields__})
    except (OSError, ValueError, TypeError):
        return None


def save_session(session: Session) -> None:
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(asdict(session), ensure_ascii=False, indent=2)
    fd = os.open(SESSION_FILE, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(payload)


def update_session(**changes) -> None:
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
