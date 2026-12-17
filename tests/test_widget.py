"""ChatOpsWidget (公開 API) のテスト。サーバーには接続せず、バックエンドの通知を直接流します。"""

import json
import os
from datetime import datetime

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6.QtWidgets")

from PySide6.QtWidgets import QApplication, QLabel  # noqa: E402

from shellarc_chatops import ChatOpsWidget  # noqa: E402
from shellarc_chatops.chat import session_store  # noqa: E402
from shellarc_chatops.chat.models import (  # noqa: E402
    ChannelInfo, ChatMessage, EditEvent, RedactionEvent, SpaceStructure,
)  # noqa: E402


@pytest.fixture
def make(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(session_store, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(session_store, "SESSION_FILE", tmp_path / "session.json")
    made = []

    def _make(**kw):
        w = ChatOpsWidget(**kw)
        monkeypatch.setattr(w._backend, "submit", lambda coro, what="": coro.close())
        made.append(w)
        return w
    yield _make
    for w in made:
        w._backend.shutdown()
    app.processEvents()


def _login(w, pivots=("", "")):
    w._backend.login_succeeded.emit("@me:x", "Me")
    st = SpaceStructure("!s:x", "S", uncategorized=[
        ChannelInfo(f"!c{i}:x", f"c{i}", joined=True, channel_pivot=p) for i, p in enumerate(pivots)])
    w._backend.structure = st
    w._backend.structure_changed.emit(st)
    return st


def test_pivot_follows_current_channel(make):
    w = make()
    got = []
    w.channel_pivot_changed.connect(got.append)
    assert w.channel_pivot == "" and not w.set_channel_pivot("x") and not w.open_channel_pivot("x")
    _login(w, ("a", "b", "b"))
    assert w.channel_pivot == "a"
    assert w.open_channel_pivot("b") and w.channel_pivot == "b"
    w._ui.open_channel("!c2:x")                 # 同じ値のチャンネルへの切り替えでは通知しない
    assert not w.open_channel_pivot("zzz") and not w.open_channel_pivot("")
    w._backend._update_pivot("!c2:x", {"channel_pivot": "c"})
    w._backend._update_pivot("!c0:x", {"channel_pivot": "other"})   # 開いていないチャンネル
    w._backend._update_pivot("!c2:x", {"channel_pivot": 5})         # 不正な型は未設定扱い
    assert got == ["a", "b", "c", ""]
    with pytest.raises(TypeError):
        w.set_channel_pivot(1)


def test_chat_history(make):
    w = make()
    assert w.chat_history() == {}
    _login(w, ("a", ""))
    store = w._ui.store
    store.ingest("!c1:x", [ChatMessage("!c1:x", "$2", "@b:x", "B", "後", timestamp=2),
                           ChatMessage("!c1:x", "$1", "@a:x", "A", "先", timestamp=1)], live=True)
    store.add_local(ChatMessage("!c1:x", "local", "@a:x", "A", "ローカル表示"))
    store.add_local_echo(ChatMessage("!c1:x", "~t", "@me:x", "Me", "送信中", txn_id="t"))
    store.ingest("!other:x", [ChatMessage("!other:x", "$9", "@a:x", "A", "Space 外")], live=True)
    history = w.chat_history()
    assert list(history) == ["!c0:x", "!c1:x"]
    assert history["!c0:x"]["channel_pivot"] == "a" and history["!c0:x"]["messages"] == []
    assert [m["body"] for m in history["!c1:x"]["messages"]] == ["先", "後"]
    json.dumps(history)                                       # そのまま JSON にできる
    history["!c1:x"]["messages"].clear()                      # 返した値を変えても内部は変わらない
    assert len(w.chat_history()["!c1:x"]["messages"]) == 2


def test_load_chat_history_by_channel_and_period(make, monkeypatch):
    w = make()
    results, asked = [], []
    done = lambda result, error: results.append((result, error))
    assert not w.load_chat_history("!c0:x", callback=done)          # 未ログイン
    _login(w, ("", "proj"))
    monkeypatch.setattr(w._backend, "load_range", lambda *a: asked.append(a))
    assert not w.load_chat_history("zzz", callback=done)
    at = lambda day: datetime(2026, 12, day)
    ms = lambda day: int(at(day).timestamp() * 1000)
    assert w.load_chat_history("proj", at(2), at(3), callback=done)  # channel_pivot で指定
    assert asked == [(1, "!c1:x", ms(2))] and results == []
    events = [ChatMessage("!c1:x", f"${d}", "@a:x", "A", str(d), timestamp=ms(d)) for d in (1, 2, 3, 4)]
    events.append(EditEvent("!c1:x", "$e", "$2", "@a:x", "直した", timestamp=ms(4)))   # 期間後の編集
    events.append(RedactionEvent("!c1:x", "$r", "$3", timestamp=ms(4)))              # 期間後の削除
    w._backend.range_loaded.emit(1, events, "")
    result, error = results.pop()
    assert error == "" and result["room_id"] == "!c1:x" and result["channel_pivot"] == "proj"
    assert [m["body"] for m in result["messages"]] == ["直した"]
    assert w.chat_history()["!c1:x"]["messages"] == []               # 画面の履歴は変わらない
    w.load_chat_history("!c0:x", callback=done)
    w._backend.range_loaded.emit(2, [], "失敗")
    assert results.pop() == (None, "失敗")
    w.load_chat_history("!c0:x", callback=done)
    w._on_logout()
    w._backend.range_loaded.emit(3, [], "")                          # 遅れて届いても二重に呼ばない
    assert results == [(None, "ログアウトしました")]
    with pytest.raises(ValueError):
        w.load_chat_history("!c0:x", at(3), at(2), callback=done)
    with pytest.raises(TypeError):
        w.load_chat_history("!c0:x", "2026-12-01", callback=done)


def test_injected_widgets_survive_logout(make):
    bottom, side = QLabel("bottom"), QLabel("side")
    w = make(bottom_widget=bottom, side_widget=side)
    w.show()
    assert not bottom.isVisible()               # ログイン画面には出さない
    for _ in range(2):
        _login(w, ("a",))
        assert bottom.isVisible() and side.isVisible()
        w._backend.logged_out.emit()
        QApplication.sendPostedEvents(None, 52)  # DeferredDelete
        assert not bottom.isVisible() and w.channel_pivot == ""
    _login(w)
    new = QLabel("new")
    w.set_side_widget(new)
    QApplication.processEvents()
    assert w.side_widget() is new and new.isVisible() and side.parent() is None
    w.set_side_widget(None)
    assert w.side_widget() is None and not w._side.isVisible()


def test_chat_style_does_not_leak_into_injected_widgets(make):
    label = QLabel("x")
    font, color = label.font().pixelSize(), label.palette().windowText().color()
    w = make(side_widget=label)
    w.show()
    _login(w)
    label.ensurePolished()
    assert label.font().pixelSize() == font and label.palette().windowText().color() == color


def test_create_channel_dialog_passes_pivot(make, monkeypatch):
    from shellarc_chatops.ui import chatops_ui

    class Dialog(chatops_ui.CreateChannelDialog):
        def exec(self):
            self.name.setText("New Room")
            self.pivot.setText(" project-42 ")
            return 1
    monkeypatch.setattr(chatops_ui, "CreateChannelDialog", Dialog)
    w = make()
    _login(w)
    calls = []
    monkeypatch.setattr(w._backend, "create_channel", lambda *a: calls.append(a))
    w._ui._create_channel(None)
    assert calls == [("new-room", "", None, "project-42")]


def test_space_is_injected(make):
    w = make(space=" #team:x ")
    assert w._backend.fixed_space == "#team:x"
    w.show()
    assert not w._login.space.isVisible()
    free = make()
    free.show()
    assert free._login.space.isVisible()
    with pytest.raises(ValueError):
        make(space="team")
    with pytest.raises(TypeError):
        make(space=None)


def test_edit_pivot_from_channel_menu(make, monkeypatch):
    from shellarc_chatops.ui import chatops_ui
    shown = []

    class Dialog(chatops_ui.ChannelPivotDialog):
        def exec(self):
            shown.append(self.pivot.text())
            self.pivot.setText(answer)
            return 1
    monkeypatch.setattr(chatops_ui, "ChannelPivotDialog", Dialog)
    w = make()
    st = _login(w, ("a", "b"))
    calls = []
    monkeypatch.setattr(w._backend, "set_channel_pivot", lambda *a: calls.append(a))

    def edit():
        return w._ui.channel_view._chips["!c1:x"].build_menu().actions()[0]
    assert not edit().isEnabled()               # 権限が無い
    st.my_power_level = 50
    w._backend.structure_changed.emit(st)
    assert edit().isEnabled()
    for answer in ("b", " new ", ""):           # 変更なし・変更・未設定に戻す
        edit().trigger()
    assert shown == ["b"] * 3 and calls == [("!c1:x", "new"), ("!c1:x", "")]
    assert w.channel_pivot == "a"               # 開いているチャンネルは切り替わらない


def test_bulk_dialog_requires_preview(make):
    from shellarc_chatops.chat.models import CategoryInfo
    from shellarc_chatops.ui.dialogs import BulkCreateDialog
    make()
    st = SpaceStructure("!s:x", "S", uncategorized=[ChannelInfo("!a:x", "channel1")],
                        categories=[CategoryInfo("!cat:x", "開発")])
    d = BulkCreateDialog(st)
    assert not d.ok.isEnabled()
    d.run.click()
    assert d.ok.isEnabled() and len(d.values()) == 100 and "1 件は" in d.status.text()
    assert d.values()[1] == ("channel2", "", None, "pivot_2")
    d.code.setPlainText("make_channel('x', category='開発')")
    assert not d.ok.isEnabled() and d.values() == []
    d.run.click()
    assert d.values() == [("x", "", "!cat:x", "")]
    d.code.setPlainText("make_channel('x', category='無い')")
    d.run.click()
    assert not d.ok.isEnabled() and "無い" in d.status.text()
