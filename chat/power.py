"""Power Level (権限) の計算。ルームバージョン 12 の「作成者」ルールに対応。

ルームバージョン 12 (matrix.org の既定) では:
    * ルーム作成者 (m.room.create の sender と content.additional_creators) は
      無制限の権限を持つ
    * 作成者を m.room.power_levels の users に書くことは禁止 (書くとサーバーが拒否)
v11 以前のルームでは従来どおり users の値がそのまま権限です。
"""

from __future__ import annotations

from typing import Any

from nio import ErrorResponse

CREATOR_LEVEL = 2 ** 53          # 作成者の実効権限 (=無制限として扱う)
_V12_LIKE = {"org.matrix.hydra.11"}


def version_has_creator_power(version: str | None) -> bool:
    v = str(version or "1")
    return v in _V12_LIKE or (v.isdigit() and int(v) >= 12)


async def room_creators(client: Any, room_id: str) -> set[str]:
    """そのルームで無制限権限を持つ作成者の集合 (v11 以前なら空集合)。"""
    resp = await client.room_get_state(room_id)
    if isinstance(resp, ErrorResponse):
        return set()
    for ev in resp.events:
        if ev.get("type") == "m.room.create" and ev.get("state_key", "") == "":
            c = ev.get("content") or {}
            if version_has_creator_power(c.get("room_version")):
                return {ev.get("sender", "")} | {str(u) for u in (c.get("additional_creators") or [])}
            return set()
    return set()


def effective_level(user_id: str, pl_content: dict, creators: set[str]) -> int:
    if user_id in creators:
        return CREATOR_LEVEL
    users = pl_content.get("users") or {}
    return int(users.get(user_id, pl_content.get("users_default", 0)))


async def default_version_has_creator_power(backend: Any) -> bool:
    """このサーバーで新規作成されるルームが v12 系かどうか (capabilities から判定)。"""
    cached = getattr(backend, "_default_v12", None)
    if cached is not None:
        return cached
    try:
        caps = await backend.raw("GET", "/_matrix/client/v3/capabilities")
        default = ((caps.get("capabilities") or {}).get("m.room_versions") or {}).get("default")
        result = version_has_creator_power(default)
    except Exception:
        result = True   # matrix.org の現在の既定は v12
    backend._default_v12 = result
    return result
