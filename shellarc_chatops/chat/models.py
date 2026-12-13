"""UI とバックエンドの間で受け渡すデータ構造 (Qt / nio に依存しない純粋な dataclass)。"""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from enum import Enum, auto


# =============================================================================
# メッセージ
# =============================================================================
class SendState(Enum):
    SENT = auto()      # サーバーに届いている (通常)
    PENDING = auto()   # 送信中 (ローカルエコー)
    FAILED = auto()    # 送信失敗


@dataclass
class Attachment:
    name: str
    mxc_url: str = ""
    mimetype: str = "application/octet-stream"
    size: int = 0
    width: int | None = None
    height: int | None = None
    local_path: str | None = None   # アップロード前 / フェイクメッセージ用のローカルファイル
    encrypted: bool = False         # E2EE 添付 (このクライアントでは開けない)

    @property
    def is_image(self) -> bool:
        return self.mimetype.startswith("image/")


@dataclass
class ReplyInfo:
    event_id: str
    sender: str = ""
    sender_name: str = ""
    preview: str = ""           # 返信先本文の一部 (取得できたら埋める)
    resolved: bool = False


@dataclass
class ChatMessage:
    room_id: str
    event_id: str
    sender: str
    sender_name: str
    body: str
    timestamp: int = field(default_factory=lambda: int(time.time() * 1000))  # ms
    formatted_body: str | None = None
    msgtype: str = "m.text"
    attachments: list[Attachment] = field(default_factory=list)
    reply_to: ReplyInfo | None = None
    mentioned_user_ids: set[str] = field(default_factory=set)
    mentions_room: bool = False
    role_mentions: list[str] = field(default_factory=list)
    # key(絵文字) -> {sender_user_id: reaction_event_id}
    reactions: dict[str, dict[str, str]] = field(default_factory=dict)
    send_state: SendState = SendState.SENT
    send_error: str = ""
    txn_id: str | None = None
    edited: bool = False
    encrypted: bool = False
    # ---- ChatOpChatOverride 用 (サーバーを通らないフェイクメッセージ) ----
    is_local: bool = False
    local_note: str | None = None      # 例: "あなただけに表示されています"
    author_tag: str | None = None      # 送信者名の横に出すタグ (例: "SYSTEM")
    accent_color: str | None = None    # 左ボーダー色
    is_system: bool = False            # 参加/退出などのシステム表示

    @property
    def key(self) -> str:
        """ウィジェット管理用の一意キー (event_id / ローカル ID)。"""
        return self.event_id


# ---- タイムラインに流れてくる「メッセージ以外」のイベント ----------------------
@dataclass
class ReactionEvent:
    room_id: str
    event_id: str
    target_id: str
    key: str
    sender: str
    timestamp: int = 0
    txn_id: str | None = None


@dataclass
class RedactionEvent:
    room_id: str
    event_id: str
    redacts: str
    sender: str = ""
    timestamp: int = 0


@dataclass
class EditEvent:
    room_id: str
    event_id: str
    target_id: str
    sender: str
    new_body: str
    new_formatted_body: str | None = None
    timestamp: int = 0


ParsedEvent = ChatMessage | ReactionEvent | RedactionEvent | EditEvent


# =============================================================================
# サーバー (Space) 構造
# =============================================================================
@dataclass
class ChannelInfo:
    room_id: str
    name: str
    topic: str = ""
    category_id: str | None = None
    order: str | None = None
    joined: bool = False
    encrypted: bool = False
    channel_pivot: str = ""     # 利用側アプリが意味を決める文字列 ("" = 未設定)


@dataclass
class CategoryInfo:
    room_id: str
    name: str
    order: str | None = None
    channels: list[ChannelInfo] = field(default_factory=list)


@dataclass
class SpaceStructure:
    space_id: str
    name: str
    topic: str = ""
    uncategorized: list[ChannelInfo] = field(default_factory=list)
    categories: list[CategoryInfo] = field(default_factory=list)
    my_power_level: int = 0

    def all_channels(self) -> list[ChannelInfo]:
        out = list(self.uncategorized)
        for cat in self.categories:
            out.extend(cat.channels)
        return out

    def find_channel(self, room_id: str) -> ChannelInfo | None:
        for ch in self.all_channels():
            if ch.room_id == room_id:
                return ch
        return None

    def find_channel_by_pivot(self, pivot: str) -> ChannelInfo | None:
        if not pivot:
            return None
        return next((ch for ch in self.all_channels() if ch.channel_pivot == pivot), None)

    def all_room_ids(self) -> set[str]:
        ids = {self.space_id}
        ids.update(c.room_id for c in self.categories)
        ids.update(ch.room_id for ch in self.all_channels())
        return ids


# =============================================================================
# メンバー / ロール
# =============================================================================
@dataclass
class MemberInfo:
    user_id: str
    display_name: str
    power_level: int = 0


@dataclass
class Role:
    role_id: str
    name: str
    color: str = "#99aab5"
    power_level: int = 0
    mentionable: bool = True

    @staticmethod
    def new_id() -> str:
        return "r_" + uuid.uuid4().hex[:10]


@dataclass
class RoleSet:
    """Space の state `org.chatops.roles` の内容を表す。

    content 形式:
        {
          "version": 1,
          "roles": [{"id":..., "name":..., "color":"#rrggbb", "power_level":50, "mentionable":true}, ...],
          "assignments": {"@user:server": ["r_xxx", ...]}
        }
    roles リストの順番 = 表示上の優先順位 (先頭が最上位)。
    """

    roles: list[Role] = field(default_factory=list)
    assignments: dict[str, list[str]] = field(default_factory=dict)

    # ---- 変換 ----
    @classmethod
    def from_content(cls, content: dict | None) -> "RoleSet":
        content = content or {}
        roles = []
        for r in content.get("roles") or []:
            if not isinstance(r, dict) or not r.get("id"):
                continue
            try:
                pl = int(r.get("power_level", 0))
            except (TypeError, ValueError):
                pl = 0
            roles.append(Role(
                role_id=str(r["id"]),
                name=str(r.get("name", "role")),
                color=str(r.get("color") or "#99aab5"),
                power_level=pl,
                mentionable=bool(r.get("mentionable", True)),
            ))
        valid = {r.role_id for r in roles}
        assignments: dict[str, list[str]] = {}
        for uid, rids in (content.get("assignments") or {}).items():
            if isinstance(rids, list):
                kept = [x for x in rids if x in valid]
                if kept:
                    assignments[str(uid)] = kept
        return cls(roles=roles, assignments=assignments)

    def to_content(self) -> dict:
        return {
            "version": 1,
            "roles": [
                {"id": r.role_id, "name": r.name, "color": r.color,
                 "power_level": r.power_level, "mentionable": r.mentionable}
                for r in self.roles
            ],
            "assignments": {u: list(rs) for u, rs in self.assignments.items() if rs},
        }

    def copy(self) -> "RoleSet":
        return RoleSet.from_content(self.to_content())

    # ---- 参照 ----
    def get(self, role_id: str) -> Role | None:
        return next((r for r in self.roles if r.role_id == role_id), None)

    def find_by_name(self, name: str) -> Role | None:
        low = name.lower()
        return next((r for r in self.roles if r.name.lower() == low), None)

    def roles_of(self, user_id: str) -> list[Role]:
        ids = set(self.assignments.get(user_id, []))
        return [r for r in self.roles if r.role_id in ids]   # 優先順位順

    def top_role(self, user_id: str) -> Role | None:
        rs = self.roles_of(user_id)
        return rs[0] if rs else None

    def color_for(self, user_id: str) -> str | None:
        r = self.top_role(user_id)
        return r.color if r else None

    def users_with_role(self, role_id: str) -> list[str]:
        return [u for u, rs in self.assignments.items() if role_id in rs]

    def power_for(self, user_id: str) -> int:
        rs = self.roles_of(user_id)
        return max((r.power_level for r in rs), default=0)


# =============================================================================
# メンション候補
# =============================================================================
@dataclass(frozen=True)
class MentionTarget:
    kind: str          # "user" | "role" | "room"
    target_id: str     # user_id / role_id / "@room"
    display: str       # 入力欄に挿入される表示名 (@ を除く)

    @property
    def token(self) -> str:
        return "@" + self.display


def new_txn_id() -> str:
    return "chatops." + uuid.uuid4().hex


def new_local_id() -> str:
    return "local." + uuid.uuid4().hex
