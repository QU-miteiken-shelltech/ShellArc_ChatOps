"""ブラウザログイン (OAuth 2.0 デバイス認可フロー) とトークンの更新。

matrix.org の認証サーバー (MAS) では、アクセストークンは数分で失効し、refresh_token で
取り直します。refresh_token は使うたびに新しいものに置き換わるため、受け取ったら必ず保存します。

    1. discover()      認証サーバーの各エンドポイントを取得
    2. register()      このアプリをクライアントとして登録 (秘密鍵なし)
    3. start_device()  利用者に開いてもらう URL を取得
    4. wait_tokens()   利用者がブラウザで承認するまで待つ
    5. refresh()       以後、期限が近づくたびに呼ぶ
"""

from __future__ import annotations

import asyncio
import secrets
import string
from dataclasses import dataclass

import aiohttp

DEVICE_GRANT = "urn:ietf:params:oauth:grant-type:device_code"


class OAuthError(Exception):
    def __init__(self, message: str, error: str = "", status: int = 0):
        super().__init__(message)
        self.error = error
        self.status = status

    @property
    def dead(self) -> bool:
        """refresh_token が使えなくなった (ログインし直すしかない)。"""
        return self.error == "invalid_grant"


@dataclass
class Tokens:
    access_token: str
    refresh_token: str
    expires_in: int


async def _request(http: aiohttp.ClientSession, method: str, url: str, **kw) -> dict:
    async with http.request(method, url, timeout=aiohttp.ClientTimeout(total=30), **kw) as r:
        try:
            data = await r.json(content_type=None)
        except ValueError:
            data = None
        if not isinstance(data, dict):
            data = {}
        if r.status >= 400:
            error = data.get("error", "")
            raise OAuthError(data.get("error_description") or error or f"HTTP {r.status}",
                             error, r.status)
        return data


async def discover(http: aiohttp.ClientSession, homeserver: str) -> dict:
    meta = await _request(http, "GET", homeserver + "/_matrix/client/v1/auth_metadata")
    for key in ("registration_endpoint", "token_endpoint", "device_authorization_endpoint",
                "revocation_endpoint"):
        if not str(meta.get(key, "")).startswith("https://"):
            raise OAuthError(f"サーバーがブラウザログインに対応していません ({key})")
    return meta


async def register(http: aiohttp.ClientSession, meta: dict, name: str, client_uri: str) -> str:
    data = await _request(http, "POST", meta["registration_endpoint"], json={
        "client_name": name,
        "client_uri": client_uri,
        "application_type": "native",
        "token_endpoint_auth_method": "none",
        "grant_types": [DEVICE_GRANT, "refresh_token"],
        "response_types": [],
    })
    return data["client_id"]


def new_device_id() -> str:
    return "".join(secrets.choice(string.ascii_uppercase) for _ in range(10))


async def start_device(http: aiohttp.ClientSession, meta: dict, client_id: str) -> dict:
    scope = f"urn:matrix:client:api:* urn:matrix:client:device:{new_device_id()}"
    return await _request(http, "POST", meta["device_authorization_endpoint"],
                          data={"client_id": client_id, "scope": scope})


def _tokens(data: dict, old_refresh: str = "") -> Tokens:
    return Tokens(data["access_token"], data.get("refresh_token") or old_refresh,
                  int(data.get("expires_in") or 300))


async def wait_tokens(http: aiohttp.ClientSession, meta: dict, client_id: str, device: dict) -> Tokens:
    interval = int(device.get("interval") or 5)
    loop = asyncio.get_running_loop()
    deadline = loop.time() + int(device.get("expires_in") or 600)
    while loop.time() < deadline:
        await asyncio.sleep(interval)
        try:
            return _tokens(await _request(http, "POST", meta["token_endpoint"], data={
                "grant_type": DEVICE_GRANT, "device_code": device["device_code"],
                "client_id": client_id,
            }))
        except OAuthError as e:
            if e.error == "slow_down":
                interval += 5
            elif e.error == "access_denied":
                raise OAuthError("ブラウザで拒否されました", e.error) from e
            elif e.error == "expired_token":
                break
            elif e.error != "authorization_pending" and e.status < 500 and e.status != 429:
                raise
        except (aiohttp.ClientError, asyncio.TimeoutError):
            pass    # 一時的な接続エラーは次の回で再試行
    raise OAuthError("時間内に承認されませんでした。もう一度ログインしてください", "expired_token")


async def refresh(http: aiohttp.ClientSession, token_endpoint: str, client_id: str,
                  refresh_token: str) -> Tokens:
    return _tokens(await _request(http, "POST", token_endpoint, data={
        "grant_type": "refresh_token", "refresh_token": refresh_token, "client_id": client_id,
    }), refresh_token)


async def revoke(http: aiohttp.ClientSession, revocation_endpoint: str, client_id: str,
                 refresh_token: str) -> None:
    async with http.post(revocation_endpoint, timeout=aiohttp.ClientTimeout(total=10), data={
        "token": refresh_token, "token_type_hint": "refresh_token", "client_id": client_id,
    }):
        pass
