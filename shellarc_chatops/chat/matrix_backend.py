"""Matrix サーバーとの通信を担当するバックエンド (matrix-nio 使用)。

スレッド構成 (設計判断):
    Qt のイベントループ (UI スレッド) と asyncio のイベントループを両立させるため、
    asyncio ループを専用のバックグラウンドスレッドで回しています。
    * UI → バックエンド : 公開メソッド (例 `send_message`) が
      `asyncio.run_coroutine_threadsafe` でコルーチンを投入
    * バックエンド → UI : Qt シグナルを emit (スレッドをまたぐと自動でキュー接続になり、
      受信スロットは UI スレッドで実行される)
    これにより qasync などの追加ライブラリが不要になります。

E2EE について:
    nio の E2EE には libolm (python-olm) が必要で導入が重いため非対応です。
    暗号化ルームへ平文を送ってしまわないよう、送信時に明示的にブロックします。
"""

from __future__ import annotations

import asyncio
import mimetypes
import os
import threading
import time
import traceback
from pathlib import Path
from typing import Any, Awaitable

import aiohttp
from nio import AsyncClient, AsyncClientConfig, ErrorResponse, LoginResponse, SyncResponse
from nio.api import MessageDirection
from PySide6.QtCore import QObject, Signal

from . import oauth, session_store
from .config import (
    CHANNEL_PIVOT_EVENT_TYPE, CLIENT_URI, DEVICE_NAME, HISTORY_PAGE_SIZE, HOMESERVER, ROLES_EVENT_TYPE,
    SYNC_TIMELINE_LIMIT, SYNC_TIMEOUT_MS,
)
from .event_parser import ParseContext, parse_event
from .tls import ssl_context
from .mention import build_file_content, build_reaction_content
from .models import ChatMessage, MemberInfo, ReactionEvent, RoleSet, SpaceStructure

# これらの state が変わったらサイドバー (チャンネル一覧) を再構築する
_STRUCTURE_EVENTS = {
    "m.space.child", "m.space.parent", "m.room.name", "m.room.topic",
    "m.room.power_levels", "m.room.encryption", ROLES_EVENT_TYPE,
}


class MatrixApiError(Exception):
    def __init__(self, message: str, errcode: str = "", status: int = 0):
        super().__init__(message)
        self.errcode = errcode
        self.status = status


def check(resp: Any, what: str = "") -> Any:
    """nio のレスポンスがエラーなら例外にする。"""
    if isinstance(resp, ErrorResponse):
        msg = getattr(resp, "message", "") or str(resp)
        code = getattr(resp, "status_code", "") or ""
        raise MatrixApiError(f"{what}: {msg}" if what else msg, str(code))
    return resp


def is_transient(e: Exception) -> bool:
    """時間をおけば直る可能性があるエラー (ネットワーク断・サーバー側の一時障害) か。"""
    if isinstance(e, MatrixApiError):
        return e.status == 429 or e.status >= 500
    return isinstance(e, (aiohttp.ClientError, asyncio.TimeoutError, OSError))


class MatrixBackend(QObject):
    # ---- 認証 ----
    login_succeeded = Signal(str, str)          # user_id, display_name
    login_failed = Signal(str)
    browser_auth = Signal(str, str)             # ブラウザで開く URL, 確認コード
    logged_out = Signal()
    # ---- 構造 ----
    structure_changed = Signal(object)          # SpaceStructure
    channel_pivot_changed = Signal(str)         # room_id
    bulk_running = Signal(bool)                 # 一括作成の開始 / 終了
    bulk_finished = Signal(int, int, str)       # 作成数, 予定数, error ("" なら正常終了か中止)
    roles_changed = Signal(object)              # RoleSet
    members_changed = Signal(str, object)       # room_id, list[MemberInfo]
    unread_changed = Signal(str, int, int)      # room_id, notifications, highlights
    # ---- タイムライン ----
    timeline_events = Signal(str, object)       # room_id, list[ParsedEvent] (ライブ)
    history_loaded = Signal(str, object, bool)  # room_id, list[ParsedEvent], reached_start
    history_failed = Signal(str, str)
    range_loaded = Signal(int, object, str)     # request_id, list[ParsedEvent] (古い順), error
    event_fetched = Signal(str, str, object)    # room_id, event_id, ChatMessage|None
    # ---- 送信結果 ----
    send_result = Signal(str, str, str, str)    # room_id, txn_id, event_id, error("" なら成功)
    reaction_sent = Signal(object)              # ReactionEvent
    # ---- メディア ----
    media_ready = Signal(str, bytes)            # cache_key, data
    media_failed = Signal(str, str)
    download_finished = Signal(str, str)        # path, error("" なら成功)
    # ---- その他 ----
    error = Signal(str)
    status = Signal(str)

    def __init__(self, parent=None, fixed_space: str = ""):
        super().__init__(parent)
        self.fixed_space = fixed_space      # 利用側アプリが指定した Space ("" = 利用者が選ぶ)
        self.homeserver = HOMESERVER
        self.client: AsyncClient | None = None
        self.user_id = ""
        self.space_id = ""
        self.structure: SpaceStructure | None = None
        self.roles = RoleSet()
        self._http: aiohttp.ClientSession | None = None
        self._names: dict[str, str] = {}
        self._prev_batch: dict[str, str] = {}
        self._history_tokens: dict[str, str | None] = {}
        self._known_rooms: set[str] = set()
        self._pivots: dict[str, str] = {}       # room_id -> channel_pivot (同期で受け取った値)
        self._pivot_lock = asyncio.Lock()
        self._closed = False
        self._bulk_active = False
        self._bulk_cancel = False
        self._sync_task: asyncio.Task | None = None
        self._refresh_handle: asyncio.TimerHandle | None = None
        self._running = False
        # ブラウザログイン
        self._auth: session_store.Session | None = None     # トークン更新に使う情報
        self._auth_lock = asyncio.Lock()
        self._refresh_task: asyncio.Task | None = None      # 実行中の更新
        self._keepalive_task: asyncio.Task | None = None
        self._browser_task: asyncio.Task | None = None

        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._run_loop, name="matrix-asyncio", daemon=True)
        self._thread.start()

    # ======================================================================
    # スレッド基盤
    # ======================================================================
    def _run_loop(self) -> None:
        asyncio.set_event_loop(self._loop)
        self._loop.run_forever()

    def submit(self, coro: Awaitable, what: str = "") -> None:
        """UI スレッドからコルーチンを投入する。例外は error シグナルで通知。"""
        async def guarded():
            try:
                await coro
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001
                traceback.print_exc()
                self.error.emit(f"{what}に失敗しました: {e}" if what else str(e))
        asyncio.run_coroutine_threadsafe(guarded(), self._loop)

    def shutdown(self) -> None:
        if self._closed:
            return
        self._closed = True

        async def _stop():
            self._running = False
            for task in (self._sync_task, self._keepalive_task, self._browser_task):
                if task:
                    task.cancel()
            # 更新の途中で終了すると新しい refresh_token を失うので、保存まで待つ
            if self._refresh_task and not self._refresh_task.done():
                await asyncio.wait([self._refresh_task], timeout=4)
            if self.client:
                await self.client.close()
            if self._http:
                await self._http.close()
        fut = asyncio.run_coroutine_threadsafe(_stop(), self._loop)
        try:
            fut.result(timeout=5)
        except Exception:
            pass
        self._loop.call_soon_threadsafe(self._loop.stop)

    # ======================================================================
    # 生 HTTP (nio に無い API 用: Space 階層 / whoami / 認証付きメディア)
    # ======================================================================
    async def raw(self, method: str, path: str, *, json_body: dict | None = None,
                  params: dict | None = None, binary: bool = False,
                  _retried: bool = False) -> Any:
        http = self._http_session()
        headers = {}
        token = self.client.access_token if self.client else ""
        if token:
            headers["Authorization"] = f"Bearer {token}"
        async with http.request(method, self.homeserver + path, json=json_body,
                                params=params, headers=headers) as r:
            if binary and r.status < 400:
                return await r.read()
            try:
                data = await r.json(content_type=None)
            except Exception:
                data = {}
            if r.status < 400:
                return data
            error = MatrixApiError(data.get("error", f"HTTP {r.status}"),
                                   data.get("errcode", ""), r.status)
        # 期限切れなら、トークンを更新して 1 回だけやり直す
        if error.status == 401 and not _retried and await self._refresh_tokens(token):
            return await self.raw(method, path, json_body=json_body, params=params,
                                  binary=binary, _retried=True)
        raise error

    def _http_session(self) -> aiohttp.ClientSession:
        if self._http is None:
            self._http = aiohttp.ClientSession(
                connector=aiohttp.TCPConnector(ssl=ssl_context()), trust_env=True)
        return self._http

    # ======================================================================
    # トークンの更新 (ブラウザログインのみ)
    # ======================================================================
    async def _refresh_tokens(self, used_token: str) -> bool:
        """used_token が失効した・しそうなときに呼ぶ。新しいトークンが使えるなら True。

        更新情報が無い、または refresh_token が無効なら False。通信エラーは例外のまま送出します。
        """
        async with self._auth_lock:
            auth, client = self._auth, self.client
            if auth is None or client is None:
                return False
            if client.access_token != used_token:
                return True         # 他の処理が更新済み
            self._refresh_task = asyncio.ensure_future(self._do_refresh(auth, client))
            return await asyncio.shield(self._refresh_task)

    async def _do_refresh(self, auth: session_store.Session, client: AsyncClient) -> bool:
        # 同じ PC の別プロセスが先に更新していたら、それを使う (古い refresh_token は使えない)
        stored = session_store.load_session()
        if (stored and stored.user_id == auth.user_id and stored.device_id == auth.device_id
                and stored.refresh_token != auth.refresh_token
                and stored.expires_at > time.time() + 60):
            auth = self._auth = stored
            client.access_token = stored.access_token
            return True
        try:
            tokens = await oauth.refresh(self._http_session(), auth.token_endpoint,
                                         auth.client_id, auth.refresh_token)
        except oauth.OAuthError as e:
            if e.dead:
                return False
            raise MatrixApiError(f"トークンを更新できませんでした: {e}", e.error, e.status) from e
        auth.access_token = client.access_token = tokens.access_token
        auth.refresh_token = tokens.refresh_token
        auth.expires_at = time.time() + tokens.expires_in
        session_store.update_session(
            access_token=auth.access_token, refresh_token=auth.refresh_token,
            expires_at=auth.expires_at)
        return True

    async def _keepalive(self) -> None:
        """期限の 1 分前に更新する。スリープ中に進まないタイマーがあるので、時計で確認する。"""
        while self._auth is not None and self.client is not None:
            if time.time() >= self._auth.expires_at - 60:
                try:
                    if not await self._refresh_tokens(self.client.access_token):
                        return      # 失効。同期ループが検知してログイン画面に戻す
                except Exception as e:  # noqa: BLE001  (ネットワーク断など。次の回で再試行)
                    print(f"トークンの更新に失敗: {e}")
            await asyncio.sleep(15)

    # ======================================================================
    # 認証
    # ======================================================================
    def login_password(self, user: str, password: str, space_ref: str) -> None:
        self.submit(self._login(user=user, password=password, token=None, space_ref=space_ref))

    def login_token(self, access_token: str, space_ref: str) -> None:
        self.submit(self._login(user="", password=None, token=access_token, space_ref=space_ref))

    def login_browser(self, space_ref: str) -> None:
        async def _do():
            self._browser_task = asyncio.current_task()
            await self._login_browser(space_ref)
        self.submit(_do(), "ブラウザログイン")

    def cancel_browser_login(self) -> None:
        def _cancel():
            if self._browser_task and not self._browser_task.done():
                self._browser_task.cancel()
                self.login_failed.emit("ログインを中止しました")
        self._loop.call_soon_threadsafe(_cancel)

    def restore(self, session: session_store.Session) -> None:
        self.submit(self._restore(session))

    def _make_client(self, user: str = "") -> AsyncClient:
        cfg = AsyncClientConfig(encryption_enabled=False, store_sync_tokens=False)
        return AsyncClient(self.homeserver, user, config=cfg, ssl=ssl_context())

    def _reset_state(self) -> None:
        """前のログインの情報を捨てる (ログアウト・セッション失効・再ログイン時)。"""
        self._auth = None
        if self._keepalive_task is not None:
            self._keepalive_task.cancel()
            self._keepalive_task = None
        if self._refresh_handle is not None:
            self._refresh_handle.cancel()
            self._refresh_handle = None
        self.space_id = ""
        self.structure = None
        self.roles = RoleSet()
        self._default_v12 = None
        self._names.clear()
        self._prev_batch.clear()
        self._history_tokens.clear()
        self._known_rooms.clear()
        self._pivots.clear()

    async def _retry_transient(self, func):
        """一時的なエラーの間は待って再試行する。ログアウトされたら打ち切る。"""
        client = self.client
        backoff = 2
        while True:
            try:
                return await func()
            except Exception as e:  # noqa: BLE001
                if not is_transient(e):
                    raise
                self.status.emit(f"サーバーに接続できません。再試行します… ({e})")
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, 60)
                if self.client is not client:
                    raise asyncio.CancelledError

    async def _login(self, user: str, password: str | None, token: str | None, space_ref: str) -> None:
        self._reset_state()
        if self.fixed_space:
            space_ref = ""      # 利用者が選んだ Space としては記録しない
        try:
            if token and token.startswith("mat_"):
                raise MatrixApiError("このトークンは数分で失効します。「ブラウザでログイン」を使ってください")
            if token:
                self.client = self._make_client()
                self.client.access_token = token
                who = await self.raw("GET", "/_matrix/client/v3/account/whoami")
                self.client.restore_login(who["user_id"], who.get("device_id") or "", token)
            else:
                self.client = self._make_client(user)
                resp = await self.client.login(password=password, device_name=DEVICE_NAME)
                if not isinstance(resp, LoginResponse):
                    raise MatrixApiError(getattr(resp, "message", str(resp)))
            self.user_id = self.client.user_id
            session_store.save_session(session_store.Session(
                homeserver=self.homeserver, user_id=self.client.user_id,
                device_id=self.client.device_id or "", access_token=self.client.access_token,
                space_id=space_ref.strip(),
            ))
        except Exception as e:  # noqa: BLE001
            self.client = None
            self.login_failed.emit(f"ログインできませんでした: {e}")
            return
        await self._after_login(space_ref.strip())

    async def _login_browser(self, space_ref: str) -> None:
        self._reset_state()
        self.client = None
        space_ref = "" if self.fixed_space else space_ref.strip()
        try:
            http = self._http_session()
            meta = await oauth.discover(http, self.homeserver)
            client_id = await oauth.register(http, meta, DEVICE_NAME, CLIENT_URI)
            device = await oauth.start_device(http, meta, client_id)
            url = device.get("verification_uri_complete") or device["verification_uri"]
            if not url.startswith("https://"):
                raise oauth.OAuthError("認証サーバーが返した URL が不正です")
            self.browser_auth.emit(url, device.get("user_code", ""))
            tokens = await oauth.wait_tokens(http, meta, client_id, device)
            expires_at = time.time() + tokens.expires_in
            self.client = self._make_client()
            self.client.access_token = tokens.access_token
            who = await self.raw("GET", "/_matrix/client/v3/account/whoami")
            self.client.restore_login(who["user_id"], who.get("device_id") or "", tokens.access_token)
            self.user_id = who["user_id"]
            self._auth = session_store.Session(
                homeserver=self.homeserver, user_id=self.user_id,
                device_id=who.get("device_id") or "", access_token=tokens.access_token,
                space_id=space_ref, refresh_token=tokens.refresh_token, client_id=client_id,
                token_endpoint=meta["token_endpoint"],
                revocation_endpoint=meta["revocation_endpoint"], expires_at=expires_at)
            session_store.save_session(self._auth)
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001
            self.client = None
            self.login_failed.emit(f"ログインできませんでした: {e}")
            return
        self._keepalive_task = asyncio.ensure_future(self._keepalive())
        await self._after_login(space_ref)

    async def _restore(self, s: session_store.Session) -> None:
        self.client = self._make_client(s.user_id)
        self.client.restore_login(s.user_id, s.device_id, s.access_token)
        self.user_id = s.user_id
        if s.refresh_token:
            self._auth = s
            self._keepalive_task = asyncio.ensure_future(self._keepalive())
        try:
            await self._retry_transient(
                lambda: self.raw("GET", "/_matrix/client/v3/account/whoami"))
        except Exception as e:  # noqa: BLE001
            # トークンが無効と分かったときだけ保存済みセッションを消す
            if getattr(e, "status", 0) == 401:
                session_store.clear_session()
            self.client = None
            self._reset_state()
            self.login_failed.emit(f"保存されたセッションを使えません。再ログインしてください ({e})")
            return
        await self._after_login(s.space_id)

    async def _after_login(self, space_ref: str) -> None:
        assert self.client is not None
        name = self.user_id
        try:
            prof = await self.client.get_displayname(self.user_id)
            name = getattr(prof, "displayname", None) or name
        except Exception:
            pass
        self._names[self.user_id] = name
        self.login_succeeded.emit(self.user_id, name)
        self.status.emit("サーバーに接続中…")
        try:
            from .space_service import SpaceService
            if self.fixed_space:
                self.space_id = await self._retry_transient(
                    lambda: SpaceService(self).join_space(self.fixed_space))
            else:
                self.space_id = await self._retry_transient(
                    lambda: SpaceService(self).resolve_or_bootstrap(space_ref))
                session_store.update_session(space_id=self.space_id)
        except Exception as e:  # noqa: BLE001
            self.status.emit("サーバー (Space) に参加できていません。招待されているか確認してから、"
                             "アプリを起動し直してください。")
            self.error.emit(f"サーバー (Space) に参加できませんでした: {e}")
            return
        self._running = True
        self._sync_task = asyncio.ensure_future(self._sync_loop())

    def logout(self) -> None:
        async def _do():
            self._running = False
            if self._sync_task:
                self._sync_task.cancel()
            if self.client:
                try:
                    # nio は接続できないと再試行し続けるので、時間を区切る
                    async with self._auth_lock:     # 更新中なら終わるのを待つ
                        auth = self._auth
                        if auth is not None:        # ブラウザログインは認証サーバー側で無効化する
                            await oauth.revoke(self._http_session(), auth.revocation_endpoint,
                                               auth.client_id, auth.refresh_token)
                        else:
                            await asyncio.wait_for(self.client.logout(), timeout=10)
                except Exception:
                    pass
                await self.client.close()
            self.client = None
            self._reset_state()
            session_store.clear_session()
            self.logged_out.emit()
        self.submit(_do(), "ログアウト")

    # ======================================================================
    # 同期ループ
    # ======================================================================
    def _sync_filter(self) -> dict:
        return {
            "room": {
                "timeline": {"limit": SYNC_TIMELINE_LIMIT},
                "state": {"lazy_load_members": True},
                "ephemeral": {"not_types": ["*"]},
            },
            "presence": {"not_types": ["*"]},
        }

    async def _sync_loop(self) -> None:
        assert self.client is not None
        first = True
        backoff = 2
        while self._running and self.client is not None:
            used_token = self.client.access_token
            try:
                resp = await self.client.sync(
                    timeout=0 if first else SYNC_TIMEOUT_MS,
                    sync_filter=self._sync_filter(),
                    full_state=first,
                )
            except asyncio.CancelledError:
                return
            except Exception as e:  # noqa: BLE001  (ネットワーク断など)
                self.status.emit(f"接続が切れました。再接続します… ({e})")
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, 60)
                continue
            if not isinstance(resp, SyncResponse):
                code = getattr(resp, "status_code", "")
                if code in ("M_UNKNOWN_TOKEN", "M_MISSING_TOKEN"):
                    try:
                        refreshed = await self._refresh_tokens(used_token)
                    except Exception as e:  # noqa: BLE001  (更新先に繋がらない。ログインは保つ)
                        self.status.emit(f"接続が切れました。再接続します… ({e})")
                        refreshed = True
                    if refreshed:
                        await asyncio.sleep(backoff)
                        backoff = min(backoff * 2, 60)
                        continue
                    session_store.clear_session()
                    self._running = False
                    self._reset_state()
                    self.login_failed.emit("セッションが失効しました。再ログインしてください。")
                    return
                self.status.emit(f"同期エラー: {getattr(resp, 'message', resp)}")
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, 60)
                continue
            backoff = 2
            try:
                await self._process_sync(resp, first)
            except Exception:  # noqa: BLE001
                traceback.print_exc()
            if first:
                first = False
                await self.refresh_structure()
                self.status.emit("")

    async def _process_sync(self, resp: SyncResponse, first: bool) -> None:
        need_refresh = False
        need_roles = False
        ctx = self._ctx()
        watched = self.structure.all_room_ids() if self.structure else set()

        for room_id, info in resp.rooms.join.items():
            tl = info.timeline
            if room_id not in self._prev_batch and getattr(tl, "prev_batch", None):
                self._prev_batch[room_id] = tl.prev_batch
            raw_state = [getattr(e, "source", {}) for e in (info.state or [])]
            raw_tl = [getattr(e, "source", {}) for e in (tl.events or [])]

            for src in raw_state + raw_tl:
                et = src.get("type")
                if et == "m.room.member" and src.get("content", {}).get("displayname"):
                    self._names[src.get("state_key", "")] = src["content"]["displayname"]
                if et == CHANNEL_PIVOT_EVENT_TYPE and src.get("state_key") == "":
                    self._update_pivot(room_id, src.get("content"))
                if room_id in watched or room_id == self.space_id:
                    if et in _STRUCTURE_EVENTS:
                        need_refresh = True
                        if et == ROLES_EVENT_TYPE and room_id == self.space_id:
                            need_roles = True

            parsed = []
            for src in raw_tl:
                src.setdefault("room_id", room_id)
                p = parse_event(src, room_id, ctx)
                if p is not None:
                    parsed.append(p)
            if parsed:
                self.timeline_events.emit(room_id, parsed)

        # 自分が新しく参加したルームが Space 内のものかもしれないので再構築
        # (Space 外のルームの新着のたびに再構築しないよう、初めて見るルームだけを対象にする)
        new_rooms = set(resp.rooms.join) - self._known_rooms
        self._known_rooms |= new_rooms
        if not first and new_rooms:
            need_refresh = True

        # 未読数 (サーバーの通知カウント)
        for rid in watched:
            room = self.client.rooms.get(rid) if self.client else None
            if room is not None:
                self.unread_changed.emit(rid, int(getattr(room, "unread_notifications", 0) or 0),
                                         int(getattr(room, "unread_highlights", 0) or 0))

        if not first:
            if need_roles:
                await self.reload_roles()
            if need_refresh:
                self._schedule_refresh()

    def _schedule_refresh(self) -> None:
        if self._refresh_handle is not None:
            self._refresh_handle.cancel()
        self._refresh_handle = self._loop.call_later(
            1.0, lambda: asyncio.ensure_future(self.refresh_structure()))

    # ======================================================================
    # 構造 / ロール / メンバー
    # ======================================================================
    async def refresh_structure(self) -> None:
        from .space_service import SpaceService
        try:
            self.structure = await SpaceService(self).build_structure(auto_join=True)
        except Exception as e:  # noqa: BLE001
            self.error.emit(f"チャンネル一覧を取得できませんでした: {e}")
            return
        # 一覧の取得中に届いた変更も反映されるよう、通知の直前に入れる
        for ch in self.structure.all_channels():
            ch.channel_pivot = self._pivots.get(ch.room_id, "")
        self.structure_changed.emit(self.structure)
        await self.reload_roles()

    def _update_pivot(self, room_id: str, content: Any) -> None:
        value = content.get("channel_pivot") if isinstance(content, dict) else None
        value = value if isinstance(value, str) else ""
        if self._pivots.get(room_id, "") == value:
            return
        self._pivots[room_id] = value
        ch = self.structure.find_channel(room_id) if self.structure else None
        if ch is not None:
            ch.channel_pivot = value
            self.channel_pivot_changed.emit(room_id)

    def set_channel_pivot(self, room_id: str, value: str) -> None:
        """サーバーに保存する。画面への反映は同期で戻ってきたときに行う。"""
        async def _do():
            assert self.client is not None
            async with self._pivot_lock:    # 続けて呼ばれても呼び出し順に保存する
                check(await self.client.room_put_state(
                    room_id, CHANNEL_PIVOT_EVENT_TYPE, {"channel_pivot": value}, state_key=""))
        self.submit(_do(), "channel_pivot の保存")

    def request_refresh(self) -> None:
        self.submit(self.refresh_structure(), "再読み込み")

    async def reload_roles(self) -> None:
        from .role_service import RoleService
        self.roles = await RoleService(self).load()
        self.roles_changed.emit(self.roles)

    def save_roles(self, roles: RoleSet) -> None:
        from .role_service import RoleService
        async def _do():
            await RoleService(self).save_and_apply(roles)
            await self.reload_roles()
            self.status.emit("ロールを保存しました")
        self.submit(_do(), "ロールの保存")

    def create_channel(self, name: str, topic: str, category_id: str | None,
                       channel_pivot: str = "") -> None:
        from .space_service import SpaceService
        async def _do():
            await SpaceService(self).create_channel(name, topic, category_id, channel_pivot)
            await self.refresh_structure()
        self.submit(_do(), "チャンネルの作成")

    def create_channels(self, items: list[tuple[str, str, str | None, str]]) -> None:
        """(名前, トピック, カテゴリー ID, channel_pivot) を順に作成する。失敗したらそこで止める。"""
        from .space_service import SpaceService
        if self._bulk_active:
            return
        self._bulk_active, self._bulk_cancel = True, False
        self.bulk_running.emit(True)

        async def _do():
            client, done, error = self.client, 0, ""
            try:
                for i, (name, topic, category_id, pivot) in enumerate(items, 1):
                    if self._bulk_cancel or self.client is not client:
                        break
                    self.status.emit(f"チャンネルを作成中… {i} / {len(items)}  #{name}")
                    await SpaceService(self).create_channel(name, topic, category_id, pivot)
                    done += 1
            except Exception as e:  # noqa: BLE001
                traceback.print_exc()
                error = f"#{name}: {e}"
            finally:
                self._bulk_active = False
                self.bulk_running.emit(False)
            if client is None or self.client is not client:
                return      # 作成中にログアウトした
            self.status.emit("")
            self.bulk_finished.emit(done, len(items), error)
            await self.refresh_structure()
        self.submit(_do(), "チャンネルの一括作成")

    def cancel_bulk(self) -> None:
        """作成中の 1 件が終わったところで止める。"""
        self._bulk_cancel = True

    def create_category(self, name: str) -> None:
        from .space_service import SpaceService
        async def _do():
            await SpaceService(self).create_category(name)
            await self.refresh_structure()
        self.submit(_do(), "カテゴリーの作成")

    def fetch_members(self, room_id: str) -> None:
        async def _do():
            assert self.client is not None
            resp = check(await self.client.joined_members(room_id), "メンバー取得")
            room = self.client.rooms.get(room_id)
            out = []
            for m in resp.members:
                dn = m.display_name or m.user_id.split(":")[0].lstrip("@")
                self._names[m.user_id] = dn
                pl = room.power_levels.get_user_level(m.user_id) if room else 0
                out.append(MemberInfo(m.user_id, dn, pl))
            out.sort(key=lambda x: x.display_name.lower())
            self.members_changed.emit(room_id, out)
        self.submit(_do(), "メンバー一覧の取得")

    # ======================================================================
    # 名前解決 (どちらのスレッドからも呼ばれる)
    # ======================================================================
    def name_of(self, user_id: str) -> str:
        n = self._names.get(user_id)
        if n:
            return n
        if self.client is not None:
            try:
                for room in list(self.client.rooms.values()):
                    u = room.users.get(user_id)
                    if u is not None and u.display_name:
                        self._names[user_id] = u.display_name
                        return u.display_name
            except RuntimeError:  # 同期中に dict が変化した場合
                pass
        return user_id.split(":")[0].lstrip("@") if user_id else "?"

    def _ctx(self) -> ParseContext:
        return ParseContext(self.user_id, self.name_of)

    def room_is_encrypted(self, room_id: str) -> bool:
        room = self.client.rooms.get(room_id) if self.client else None
        return bool(room and room.encrypted)

    def my_power_in(self, room_id: str) -> int:
        room = self.client.rooms.get(room_id) if self.client else None
        if room is None:
            return 0
        return room.power_levels.get_user_level(self.user_id)

    # ======================================================================
    # 履歴
    # ======================================================================
    def load_history(self, room_id: str) -> None:
        async def _do():
            try:
                assert self.client is not None
                if room_id in self._history_tokens and self._history_tokens[room_id] is None:
                    self.history_loaded.emit(room_id, [], True)
                    return
                token = self._history_tokens.get(room_id) or self._prev_batch.get(room_id) \
                    or self.client.next_batch
                resp = await self.client.room_messages(
                    room_id, start=token, direction=MessageDirection.back, limit=HISTORY_PAGE_SIZE)
                if isinstance(resp, ErrorResponse):
                    self.history_failed.emit(room_id, getattr(resp, "message", str(resp)))
                    return
                ctx = self._ctx()
                parsed = []
                for ev in resp.chunk:
                    src = dict(getattr(ev, "source", {}) or {})
                    if not src:
                        continue
                    src.setdefault("room_id", room_id)
                    p = parse_event(src, room_id, ctx)
                    if p is not None:
                        parsed.append(p)
                parsed.reverse()  # 古い順に
                reached = not resp.chunk or not resp.end or resp.end == token
                self._history_tokens[room_id] = None if reached else resp.end
                self.history_loaded.emit(room_id, parsed, reached)
            except Exception as e:  # noqa: BLE001  (読み込み中のまま固まらないように通知)
                traceback.print_exc()
                self.history_failed.emit(room_id, str(e))
        self.submit(_do(), "履歴の読み込み")

    def load_range(self, request_id: int, room_id: str, since_ms: int) -> None:
        """最新から since_ms まで過去ログをたどる。チャット画面の読み込み位置は変えない。

        期間より後の編集・削除・リアクションも反映できるよう、常に最新から読みます。
        """
        async def _do():
            try:
                client = self.client
                assert client is not None
                token, events = client.next_batch or "", []
                while True:
                    resp = await client.room_messages(
                        room_id, start=token, direction=MessageDirection.back, limit=100)
                    if self.client is not client:
                        raise MatrixApiError("ログアウトしました")
                    check(resp)
                    ctx, older = self._ctx(), True
                    for ev in resp.chunk:
                        src = dict(getattr(ev, "source", {}) or {})
                        if not src:
                            continue
                        src.setdefault("room_id", room_id)
                        older = older and src.get("origin_server_ts", 0) < since_ms
                        p = parse_event(src, room_id, ctx)
                        if p is not None:
                            events.append(p)
                    # 1 ページ丸ごと期間より古くなるか、ルームの先頭に着いたら終わり
                    if not resp.end or resp.end == token or (resp.chunk and older):
                        break
                    token = resp.end
                events.reverse()
                self.range_loaded.emit(request_id, events, "")
            except Exception as e:  # noqa: BLE001  (呼び出し側が待ち続けないように必ず通知)
                traceback.print_exc()
                self.range_loaded.emit(request_id, [], str(e) or type(e).__name__)
        self.submit(_do(), "履歴の読み込み")

    def fetch_event(self, room_id: str, event_id: str) -> None:
        async def _do():
            assert self.client is not None
            resp = await self.client.room_get_event(room_id, event_id)
            msg = None
            if not isinstance(resp, ErrorResponse):
                src = dict(getattr(resp.event, "source", {}) or {})
                p = parse_event(src, room_id, self._ctx()) if src else None
                msg = p if isinstance(p, ChatMessage) else None
            self.event_fetched.emit(room_id, event_id, msg)
        self.submit(_do())

    def mark_read(self, room_id: str, event_id: str) -> None:
        async def _do():
            assert self.client is not None
            await self.client.room_read_markers(room_id, fully_read_event=event_id, read_event=event_id)
        self.submit(_do())

    # ======================================================================
    # 送信
    # ======================================================================
    def send_message(self, room_id: str, content: dict, txn_id: str) -> None:
        async def _do():
            try:
                await self._send_event(room_id, "m.room.message", content, txn_id)
            except Exception as e:  # noqa: BLE001
                self.send_result.emit(room_id, txn_id, "", str(e))
        self.submit(_do())

    async def _send_event(self, room_id: str, event_type: str, content: dict, txn_id: str) -> str:
        assert self.client is not None
        if self.room_is_encrypted(room_id):
            raise MatrixApiError("暗号化されたチャンネルには送信できません (E2EE 非対応)")
        resp = check(await self.client.room_send(
            room_id, event_type, content, tx_id=txn_id, ignore_unverified_devices=True))
        self.send_result.emit(room_id, txn_id, resp.event_id, "")
        return resp.event_id

    def upload_and_send(self, room_id: str, path: str, txn_id: str,
                        width: int | None, height: int | None, reply_to: ChatMessage | None) -> None:
        async def _do():
            assert self.client is not None
            try:
                if self.room_is_encrypted(room_id):
                    raise MatrixApiError("暗号化されたチャンネルには送信できません (E2EE 非対応)")
                p = Path(path)
                size = p.stat().st_size
                mime = mimetypes.guess_type(p.name)[0] or "application/octet-stream"
                with p.open("rb") as f:
                    resp, _ = await self.client.upload(f, content_type=mime, filename=p.name, filesize=size)
                check(resp, "アップロード")
                content = build_file_content(p.name, resp.content_uri, mime, size, width, height, reply_to)
                await self._send_event(room_id, "m.room.message", content, txn_id)
            except Exception as e:  # noqa: BLE001
                self.send_result.emit(room_id, txn_id, "", str(e))
        self.submit(_do())

    def send_reaction(self, room_id: str, target_event_id: str, key: str) -> None:
        async def _do():
            assert self.client is not None
            if self.room_is_encrypted(room_id):
                raise MatrixApiError("暗号化されたチャンネルには送信できません")
            resp = check(await self.client.room_send(
                room_id, "m.reaction", build_reaction_content(target_event_id, key),
                ignore_unverified_devices=True), "リアクション")
            self.reaction_sent.emit(ReactionEvent(room_id, resp.event_id, target_event_id,
                                                  key, self.user_id))
        self.submit(_do(), "リアクション")

    def redact(self, room_id: str, event_id: str, reason: str | None = None) -> None:
        async def _do():
            assert self.client is not None
            check(await self.client.room_redact(room_id, event_id, reason=reason), "削除")
        self.submit(_do(), "削除")

    # ======================================================================
    # メディア (matrix.org は 2024 年以降「認証付きメディア」必須のため v1 API を直接叩く)
    # ======================================================================
    @staticmethod
    def _split_mxc(mxc: str) -> tuple[str, str]:
        if not mxc.startswith("mxc://"):
            raise MatrixApiError(f"不正な mxc URL: {mxc}")
        server, _, media_id = mxc[6:].partition("/")
        return server, media_id

    def fetch_media(self, cache_key: str, mxc: str, thumb: tuple[int, int] | None = None) -> None:
        async def _do():
            try:
                server, media_id = self._split_mxc(mxc)
                if thumb:
                    data = await self.raw(
                        "GET", f"/_matrix/client/v1/media/thumbnail/{server}/{media_id}",
                        params={"width": str(thumb[0]), "height": str(thumb[1]), "method": "scale"},
                        binary=True)
                else:
                    data = await self.raw("GET", f"/_matrix/client/v1/media/download/{server}/{media_id}",
                                          binary=True)
                self.media_ready.emit(cache_key, bytes(data))
            except Exception as e:  # noqa: BLE001
                self.media_failed.emit(cache_key, str(e))
        self.submit(_do())

    def download_to(self, mxc: str, path: str) -> None:
        async def _do():
            try:
                server, media_id = self._split_mxc(mxc)
                data = await self.raw("GET", f"/_matrix/client/v1/media/download/{server}/{media_id}",
                                      binary=True)
                tmp = path + ".part"
                with open(tmp, "wb") as f:
                    f.write(data)
                os.replace(tmp, path)
                self.download_finished.emit(path, "")
            except Exception as e:  # noqa: BLE001
                self.download_finished.emit(path, str(e))
        self.submit(_do())
