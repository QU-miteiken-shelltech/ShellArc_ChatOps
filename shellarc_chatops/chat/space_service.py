"""Discord の「サーバー / カテゴリー / チャンネル」を Matrix の Space で表現する。

マッピング (設計判断):
    サーバー      = ルート Space (1 つだけ)
    カテゴリー    = ルート Space 直下のサブ Space
    テキストチャンネル = ルート Space 直下 or カテゴリー直下の通常ルーム
並び順は m.space.child の "order" フィールド (無ければ作成時刻順)。
この方式は Element / Cinny など他クライアントの Space 表示とも互換です。
"""

from __future__ import annotations

from typing import TYPE_CHECKING
from urllib.parse import quote

from nio import ErrorResponse
from nio.api import RoomVisibility

from .config import CHANNEL_PIVOT_EVENT_TYPE
from .models import CategoryInfo, ChannelInfo, SpaceStructure
from .power import default_version_has_creator_power, effective_level, room_creators

if TYPE_CHECKING:
    from .matrix_backend import MatrixBackend

ACCOUNT_DATA_TYPE = "org.chatops.server"


class SpaceService:
    def __init__(self, backend: "MatrixBackend"):
        from .matrix_backend import check
        self._check = check
        self.b = backend
        assert backend.client is not None
        self.client = backend.client

    @property
    def server_name(self) -> str:
        return self.b.user_id.split(":", 1)[1]

    # ------------------------------------------------------------------ 起動時
    async def join_space(self, ref: str) -> str:
        """ref (ID / #エイリアス) の Space に参加して ID を返す。"""
        resp = self._check(await self.client.join(ref), "Space への参加")
        await self._require_space(resp.room_id)
        return resp.room_id

    async def _require_space(self, room_id: str) -> None:
        resp = await self.client.room_get_state_event(room_id, "m.room.create")
        if not isinstance(resp, ErrorResponse) and resp.content.get("type") != "m.space":
            raise ValueError("指定されたルームは Space ではありません")

    async def resolve_or_bootstrap(self, ref: str) -> str:
        """Space を決定する。

        1. ref (ID / #エイリアス) が指定されていればそれに参加
        2. 未指定ならアカウントデータ org.chatops.server に記録済みの Space を使う
        3. それも無ければ初回のみ Space を 1 つ作成 (UI にサーバー作成機能は無い)
        決定した Space はアカウントデータに保存するので、他の端末でも同じになります。
        """
        space_id = ""
        if ref:
            space_id = await self.join_space(ref)
        else:
            try:
                data = await self.b.raw(
                    "GET", f"/_matrix/client/v3/user/{quote(self.b.user_id)}/account_data/{ACCOUNT_DATA_TYPE}")
                space_id = data.get("space_id", "")
            except Exception as e:
                # 「記録が無い」以外の失敗で新しい Space を作り、記録を上書きしないようにする
                if getattr(e, "status", 0) != 404:
                    raise
                space_id = ""
            if space_id:
                resp = await self.client.join(space_id)
                if isinstance(resp, ErrorResponse):
                    if resp.status_code not in ("M_FORBIDDEN", "M_NOT_FOUND"):
                        self._check(resp, "Space への参加")
                    space_id = ""
            if not space_id:
                space_id = await self._bootstrap()

            await self._require_space(space_id)

        await self._save_account_data(space_id)
        return space_id

    async def _create_space_room(self, **kwargs):
        """nio の room_create(space=True) で Space を作る。

        古い nio で space 引数が無い場合に備え、生 API (createRoom) にフォールバックします。
        """
        try:
            return await self.client.room_create(space=True, **kwargs)
        except TypeError:
            body = {"preset": "private_chat", "creation_content": {"type": "m.space"},
                    "initial_state": list(kwargs.get("initial_state", []))}
            if kwargs.get("name"):
                body["name"] = kwargs["name"]
            if kwargs.get("power_level_override"):
                body["power_level_content_override"] = kwargs["power_level_override"]
            data = await self.b.raw("POST", "/_matrix/client/v3/createRoom", json_body=body)

            class _Resp:
                room_id = data["room_id"]
            return _Resp()

    async def _save_account_data(self, space_id: str) -> None:
        try:
            await self.b.raw(
                "PUT", f"/_matrix/client/v3/user/{quote(self.b.user_id)}/account_data/{ACCOUNT_DATA_TYPE}",
                json_body={"space_id": space_id})
        except Exception:
            pass

    async def _find_orphan_space(self, name: str) -> str:
        """以前の自動作成が途中で失敗して残った Space (自分が作成・同名) を探す。"""
        try:
            data = await self.b.raw("GET", "/_matrix/client/v3/joined_rooms")
        except Exception:
            return ""
        for rid in data.get("joined_rooms") or []:
            n = await self.client.room_get_state_event(rid, "m.room.name")
            if isinstance(n, ErrorResponse) or n.content.get("name") != name:
                continue
            for ev in getattr(await self.client.room_get_state(rid), "events", []) or []:
                if (ev.get("type") == "m.room.create" and ev.get("sender") == self.b.user_id
                        and (ev.get("content") or {}).get("type") == "m.space"):
                    return rid
        return ""

    async def _bootstrap(self) -> str:
        local = self.b.user_id.split(":")[0].lstrip("@")
        name = f"{local} のサーバー"
        space_id = await self._find_orphan_space(name)
        if not space_id:
            resp = self._check(await self._create_space_room(
                name=name, visibility=RoomVisibility.private,
                initial_state=[_history_shared()],
            ), "Space の作成")
            space_id = resp.room_id
        self.b.space_id = space_id
        # 既定チャンネルの作成に失敗しても同じ Space を再利用できるよう、先に記録する
        await self._save_account_data(space_id)
        try:
            if not self._children(await self._root_info()):
                cat_id = await self.create_category("テキストチャンネル")
                await self.create_channel("一般", "", cat_id)
        except Exception as e:  # noqa: BLE001
            self.b.error.emit(f"既定のチャンネルを作成できませんでした (メニューから作成できます): {e}")
        return space_id

    async def _root_info(self) -> dict:
        for r in await self._hierarchy():
            if r.get("room_id") == self.b.space_id:
                return r
        return {}

    # ------------------------------------------------------------------ 構造取得
    async def _hierarchy(self) -> list[dict]:
        rooms: list[dict] = []
        params = {"max_depth": "2", "limit": "100"}
        path = f"/_matrix/client/v1/rooms/{quote(self.b.space_id, safe='')}/hierarchy"
        for _ in range(20):
            data = await self.b.raw("GET", path, params=params)
            rooms.extend(data.get("rooms") or [])
            nb = data.get("next_batch")
            if not nb:
                break
            params = {**params, "from": nb}
        return rooms

    @staticmethod
    def _children(room: dict) -> list[tuple[str, dict, int]]:
        out = []
        for cs in room.get("children_state") or []:
            if cs.get("type") != "m.space.child":
                continue
            content = cs.get("content") or {}
            if not content.get("via"):
                continue  # via が無い = 削除済み
            out.append((cs.get("state_key", ""), content, int(cs.get("origin_server_ts") or 0)))

        def key(item):
            _, c, ts = item
            order = c.get("order")
            valid = isinstance(order, str) and 0 < len(order) <= 50 and all(0x20 <= ord(ch) <= 0x7E for ch in order)
            return (0 if valid else 1, order if valid else "", ts, item[0])
        return sorted(out, key=key)

    async def build_structure(self, auto_join: bool = True) -> SpaceStructure:
        rooms = await self._hierarchy()
        by_id = {r.get("room_id"): r for r in rooms}
        root = by_id.get(self.b.space_id, {})
        joined_rooms = self.client.rooms

        def channel(rid: str, info: dict, cat: str | None, order) -> ChannelInfo:
            room = joined_rooms.get(rid)
            return ChannelInfo(
                room_id=rid,
                name=info.get("name") or (room.display_name if room else "") or "名前なしチャンネル",
                topic=info.get("topic") or (room.topic if room and room.topic else ""),
                category_id=cat, order=order, joined=room is not None,
                encrypted=bool(room.encrypted) if room else bool(info.get("encryption")),
            )

        st = SpaceStructure(space_id=self.b.space_id,
                            name=root.get("name") or "サーバー",
                            topic=root.get("topic") or "")
        for cid, content, _ in self._children(root):
            info = by_id.get(cid)
            if info is None:
                continue
            if info.get("room_type") == "m.space":
                cat = CategoryInfo(room_id=cid, name=info.get("name") or "カテゴリー", order=content.get("order"))
                cat._joined = cid in joined_rooms  # type: ignore[attr-defined]
                for chid, chc, _ in self._children(info):
                    chinfo = by_id.get(chid)
                    if chinfo is None or chinfo.get("room_type") == "m.space":
                        continue
                    cat.channels.append(channel(chid, chinfo, cid, chc.get("order")))
                st.categories.append(cat)
            elif not info.get("room_type"):
                st.uncategorized.append(channel(cid, info, None, content.get("order")))

        if auto_join:
            # Discord と同様「サーバーにいれば全チャンネルが見える」ようにするため未参加なら自動参加
            for cat in st.categories:
                if not getattr(cat, "_joined", True):
                    await self.client.join(cat.room_id)
            for ch in st.all_channels():
                if not ch.joined:
                    resp = await self.client.join(ch.room_id)
                    ch.joined = not isinstance(resp, ErrorResponse)

        st.my_power_level = await self.my_level(self.b.space_id)
        return st

    async def my_level(self, room_id: str) -> int:
        """自分の実効権限 (v12 の作成者なら 100 として返す)。"""
        if self.b.user_id in await room_creators(self.client, room_id):
            return 100
        resp = await self.client.room_get_state_event(room_id, "m.room.power_levels")
        if isinstance(resp, ErrorResponse):
            return 0
        return effective_level(self.b.user_id, resp.content, set())

    # ------------------------------------------------------------------ 作成
    async def _space_pl_users(self) -> dict:
        resp = await self.client.room_get_state_event(self.b.space_id, "m.room.power_levels")
        users = {}
        if not isinstance(resp, ErrorResponse):
            users = dict(resp.content.get("users") or {})
        # Space の作成者 (v12 では users に載らない) は、新しいルームでも管理者 (100) として扱う
        for uid in await room_creators(self.client, self.b.space_id):
            users[uid] = 100
        if await default_version_has_creator_power(self.b):
            # ルームバージョン 12: 作成者 (自分) は自動的に無制限権限。users に書くと拒否される
            users.pop(self.b.user_id, None)
        else:
            # v11 以前: 作成者も users で 100 にしないと管理できなくなる
            users[self.b.user_id] = max(int(users.get(self.b.user_id, 0)), 100)
        return users

    async def _next_order(self, parent_id: str) -> str:
        resp = await self.client.room_get_state(parent_id)
        orders = []
        if not isinstance(resp, ErrorResponse):
            for ev in resp.events:
                if ev.get("type") == "m.space.child" and (ev.get("content") or {}).get("via"):
                    o = ev["content"].get("order")
                    if isinstance(o, str):
                        orders.append(o)
        if not orders:
            return f"{1:08d}"
        if all(o.isdigit() for o in orders):
            return f"{max(int(o) for o in orders) + 1:08d}"
        top = max(orders)
        return (top + "~")[:50] if len(top) < 50 else top

    def _restricted(self) -> dict:
        return {"type": "m.room.join_rules", "state_key": "",
                "content": {"join_rule": "restricted",
                            "allow": [{"type": "m.room_membership", "room_id": self.b.space_id}]}}

    async def _add_child(self, parent_id: str, child_id: str) -> None:
        order = await self._next_order(parent_id)
        self._check(await self.client.room_put_state(
            parent_id, "m.space.child", {"via": [self.server_name], "order": order},
            state_key=child_id), "Space への追加")

    async def create_channel(self, name: str, topic: str, category_id: str | None,
                             channel_pivot: str = "") -> str:
        parent = category_id or self.b.space_id
        pivot_state = [{"type": CHANNEL_PIVOT_EVENT_TYPE, "state_key": "",
                        "content": {"channel_pivot": channel_pivot}}] if channel_pivot else []
        resp = self._check(await self.client.room_create(
            name=name, topic=topic or None, visibility=RoomVisibility.private,
            initial_state=[
                {"type": "m.space.parent", "state_key": parent,
                 "content": {"via": [self.server_name], "canonical": True}},
                self._restricted(), _history_shared(),
                {"type": "m.room.guest_access", "state_key": "", "content": {"guest_access": "forbidden"}},
                *pivot_state,
            ],
            power_level_override={"users": await self._space_pl_users()},
        ), "チャンネルの作成")
        await self._add_child(parent, resp.room_id)
        return resp.room_id

    async def create_category(self, name: str) -> str:
        resp = self._check(await self._create_space_room(
            name=name, visibility=RoomVisibility.private,
            initial_state=[
                {"type": "m.space.parent", "state_key": self.b.space_id,
                 "content": {"via": [self.server_name], "canonical": True}},
                self._restricted(), _history_shared(),
            ],
            power_level_override={"users": await self._space_pl_users()},
        ), "カテゴリーの作成")
        await self._add_child(self.b.space_id, resp.room_id)
        return resp.room_id


def _history_shared() -> dict:
    return {"type": "m.room.history_visibility", "state_key": "",
            "content": {"history_visibility": "shared"}}
