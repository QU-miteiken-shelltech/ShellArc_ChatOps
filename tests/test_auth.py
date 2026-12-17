"""ブラウザログインのトークン更新とセッション保存のテスト。サーバーには接続しません。"""

import asyncio
import json
import os
import time

import pytest

pytest.importorskip("aiohttp")
pytest.importorskip("nio.api")
pytest.importorskip("PySide6.QtCore")

from shellarc_chatops.chat import oauth, session_store  # noqa: E402
from shellarc_chatops.chat.matrix_backend import MatrixApiError, MatrixBackend  # noqa: E402


@pytest.fixture(autouse=True)
def session_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(session_store, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(session_store, "SESSION_FILE", tmp_path / "session.json")
    return tmp_path


def _session(**kw):
    base = dict(homeserver="h", user_id="@me:x", device_id="D", access_token="a1",
                refresh_token="r1", client_id="c", token_endpoint="https://t",
                revocation_endpoint="https://v", expires_at=time.time() + 300)
    return session_store.Session(**{**base, **kw})


def _run(monkeypatch, fake_refresh, used="a1"):
    monkeypatch.setattr(oauth, "refresh", fake_refresh)
    backend = MatrixBackend()
    client = type("Client", (), {"access_token": "a1"})()

    async def main():
        backend.client, backend._auth = client, _session()
        backend._http_session = lambda: None
        return await asyncio.gather(backend._refresh_tokens(used), backend._refresh_tokens(used))

    try:
        return asyncio.run_coroutine_threadsafe(main(), backend._loop).result(5), client
    finally:
        backend.client = None
        backend.shutdown()


def test_refresh_saves_new_tokens_and_runs_once(monkeypatch):
    session_store.save_session(_session())
    calls = []

    async def fake(http, endpoint, client_id, refresh_token):
        calls.append(refresh_token)
        return oauth.Tokens("a2", "r2", 300)

    result, client = _run(monkeypatch, fake)
    assert result == [True, True] and calls == ["r1"] and client.access_token == "a2"
    saved = session_store.load_session()
    assert (saved.access_token, saved.refresh_token) == ("a2", "r2")


def test_refresh_uses_tokens_saved_by_another_process(monkeypatch):
    session_store.save_session(_session(access_token="a9", refresh_token="r9"))

    async def fake(*args):
        raise AssertionError("古い refresh_token を使ってはいけない")

    result, client = _run(monkeypatch, fake)
    assert result == [True, True] and client.access_token == "a9"


def test_revoked_refresh_token_ends_session(monkeypatch):
    async def fake(*args):
        raise oauth.OAuthError("revoked", "invalid_grant", 400)

    result, _ = _run(monkeypatch, fake)
    assert result == [False, False]


def test_server_error_keeps_session(monkeypatch):
    session_store.save_session(_session())

    async def fake(*args):
        raise oauth.OAuthError("busy", "", 503)

    with pytest.raises(MatrixApiError) as e:
        _run(monkeypatch, fake)
    assert e.value.status == 503 and session_store.load_session().refresh_token == "r1"


def test_old_session_file_still_loads_and_save_is_private(session_dir):
    path = session_dir / "session.json"
    path.write_text(json.dumps(dict(homeserver="h", user_id="u", device_id="d", access_token="t")))
    s = session_store.load_session()
    assert s.refresh_token == "" and s.expires_at == 0
    session_store.save_session(s)
    assert os.stat(path).st_mode & 0o777 == 0o600
    assert list(session_dir.iterdir()) == [path]
