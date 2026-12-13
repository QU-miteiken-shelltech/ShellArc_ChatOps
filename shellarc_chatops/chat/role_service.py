"""Discord 風ロールの保存と Power Level への反映。

Matrix にはロールの概念が無いので (設計判断):
    * ロール定義と割り当てはルート Space の state `org.chatops.roles` に保存
    * 割り当て時、そのユーザーの「所持ロールの最大 power_level」を
      Space / カテゴリー / 全チャンネルの m.room.power_levels に書き込む
      → 他の Matrix クライアントでも権限 (モデレーター等) として効く
制約:
    * 自分自身の Power Level は変更しない (誤って管理者権限を失わないため)
    * 自分以上の Power Level を持つ相手、自分より高い値は Matrix の仕様上設定不可
    * ルームバージョン 12 の作成者は無制限権限で users に書けないため対象外
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from nio import ErrorResponse

from .config import ROLES_EVENT_TYPE
from .models import RoleSet
from .power import effective_level, room_creators

if TYPE_CHECKING:
    from .matrix_backend import MatrixBackend


class RoleService:
    def __init__(self, backend: "MatrixBackend"):
        from .matrix_backend import check
        self._check = check
        self.b = backend
        assert backend.client is not None
        self.client = backend.client

    async def load(self) -> RoleSet:
        resp = await self.client.room_get_state_event(self.b.space_id, ROLES_EVENT_TYPE, "")
        if isinstance(resp, ErrorResponse):
            return RoleSet()
        return RoleSet.from_content(resp.content)

    async def save_and_apply(self, new: RoleSet) -> None:
        old = await self.load()
        self._check(await self.client.room_put_state(
            self.b.space_id, ROLES_EVENT_TYPE, new.to_content(), state_key=""), "ロールの保存")

        me = self.b.user_id
        changes: dict[str, int] = {}
        for uid in set(old.assignments) | set(new.assignments):
            if uid == me:
                continue
            if old.power_for(uid) != new.power_for(uid):
                changes[uid] = new.power_for(uid)
        if not changes:
            return

        rooms = [self.b.space_id]
        if self.b.structure:
            rooms += [c.room_id for c in self.b.structure.categories]
            rooms += [ch.room_id for ch in self.b.structure.all_channels()]

        failures = []
        for rid in rooms:
            try:
                await self._apply_room(rid, changes)
            except Exception as e:  # noqa: BLE001
                failures.append(f"{rid}: {e}")
        if failures:
            self.b.error.emit("一部のチャンネルで権限を反映できませんでした:\n" + "\n".join(failures[:5]))

    async def _apply_room(self, room_id: str, changes: dict[str, int]) -> None:
        resp = self._check(await self.client.room_get_state_event(room_id, "m.room.power_levels"),
                           "権限の取得")
        content = dict(resp.content)
        users = dict(content.get("users") or {})
        default = int(content.get("users_default", 0))
        creators = await room_creators(self.client, room_id)   # v12: 作成者は無制限権限
        my_level = effective_level(self.b.user_id, content, creators)
        changed = False
        for uid, level in changes.items():
            if uid in creators:
                continue  # 作成者は users に書けない (書く必要も無い)
            current = effective_level(uid, content, creators)
            if current >= my_level:
                continue  # 自分以上の相手は変更できない
            level = min(level, my_level, 100)
            if level <= default:
                if uid in users:
                    users.pop(uid)
                    changed = True
            elif current != level:
                users[uid] = level
                changed = True
        if changed:
            content["users"] = users
            self._check(await self.client.room_put_state(room_id, "m.room.power_levels", content),
                        "権限の更新")
