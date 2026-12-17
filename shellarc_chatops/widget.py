"""ChatOpsWidget : ライブラリの唯一の公開クラス。

ログイン画面とチャット画面の切り替え、外部ウィジェットの差し込み、
channel_pivot の受け渡しを担当します。
"""

from __future__ import annotations

from datetime import datetime
from typing import Callable

from PySide6.QtCore import QCoreApplication, Signal
from PySide6.QtWidgets import QStackedLayout, QVBoxLayout, QWidget

from .chat import session_store
from .chat.matrix_backend import MatrixBackend
from .ui.chatops_ui import ChatOpsUi
from .ui.dialogs import LoginPage


class _Slot(QWidget):
    """外部ウィジェットを 1 つ入れる枠。空のときは表示されず場所も取らない。"""

    def __init__(self, parent: QWidget):
        super().__init__(parent)
        self._widget: QWidget | None = None
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.hide()

    def widget(self) -> QWidget | None:
        return self._widget

    def set_widget(self, widget: QWidget | None) -> None:
        if widget is self._widget:
            return
        if self._widget is not None:
            self.layout().removeWidget(self._widget)
            self._widget.setParent(None)
        self._widget = widget
        if widget is not None:
            self.layout().addWidget(widget)


class ChatOpsWidget(QWidget):
    """チャットアプリ全体を 1 つの QWidget にしたもの。

    利用側アプリとやり取りするデータは、チャンネルごとの文字列 channel_pivot と、
    読み取り専用のチャット履歴 chat_history() です。
    channel_pivot の意味はライブラリ側では解釈しません。未設定は "" です。
    """

    # 開いているチャンネルの channel_pivot が変わった (切り替え・書き換え・ログアウト)
    channel_pivot_changed = Signal(str)

    def __init__(self, parent: QWidget | None = None, *, space: str = "",
                 bottom_widget: QWidget | None = None, side_widget: QWidget | None = None):
        """space: 参加する Matrix Space の ID ("!...") またはエイリアス ("#name:server")。

        指定すると常にその Space を使い、ログイン画面に Space の入力欄を出しません。
        省略すると利用者がログイン画面で指定します (空欄なら前回のもの、無ければ自動作成)。
        """
        if not isinstance(space, str):
            raise TypeError("space は str で指定してください")
        space = space.strip()
        if space and not space.startswith(("!", "#")):
            raise ValueError('space は "!" で始まる ID か "#" で始まるエイリアスで指定してください')
        super().__init__(parent)
        self._pivot = ""
        self._requests: dict[int, tuple] = {}       # load_chat_history の応答待ち
        self._request_seq = 0
        self._ui: ChatOpsUi | None = None
        self._login: LoginPage | None = None
        self._stack = QStackedLayout(self)
        self._stack.setContentsMargins(0, 0, 0, 0)
        self._bottom = _Slot(self)
        self._side = _Slot(self)

        backend = self._backend = MatrixBackend(fixed_space=space)
        backend.login_succeeded.connect(self._on_login_ok)
        backend.login_failed.connect(self._on_login_failed)
        backend.range_loaded.connect(self._on_range_loaded)
        self.destroyed.connect(lambda: backend.shutdown())
        app = QCoreApplication.instance()
        if app is not None:
            app.aboutToQuit.connect(backend.shutdown)

        sess = session_store.load_session()
        if sess and sess.access_token:
            self._show_ui()
            backend.restore(sess)
        else:
            self._show_login()
        self.set_bottom_widget(bottom_widget)
        self.set_side_widget(side_widget)

    # ==================================================================
    # channel_pivot
    # ==================================================================
    @property
    def channel_pivot(self) -> str:
        """開いているチャンネルの channel_pivot。未設定・未ログインなら ""。"""
        return self._pivot

    def set_channel_pivot(self, value: str) -> bool:
        """開いているチャンネルの channel_pivot を書き換える ("" で未設定に戻す)。

        サーバーに保存され、反映されると channel_pivot_changed が届きます。
        開いているチャンネルが無ければ False。権限不足などの失敗はチャット画面に表示されます。
        """
        if not isinstance(value, str):
            raise TypeError("channel_pivot は str で指定してください")
        return self._ui is not None and self._ui.set_channel_pivot(value)

    def open_channel_pivot(self, value: str) -> bool:
        """channel_pivot が value のチャンネルを開く。見つからなければ False。

        同じ値のチャンネルが複数あれば、一覧で最も上のものを開きます。
        """
        return self._ui is not None and self._ui.open_channel_pivot(value)

    # ==================================================================
    # チャット履歴
    # ==================================================================
    def chat_history(self) -> dict[str, dict]:
        """チャンネルごとのチャット履歴を返す。未ログイン・読み込み前は {}。

        {ルーム ID: {"name", "category", "channel_pivot", "messages": [古い順]}}

        messages の 1 件は id, sender, sender_name, timestamp (UNIX ミリ秒), body, msgtype,
        reply_to (返信先の id か None), edited, encrypted, attachments, reactions を持ちます。

        含まれるのはこの端末に読み込み済みの分だけです (起動時は各チャンネルの直近のみ。
        チャット画面で上にさかのぼると増えます)。呼ぶたびに新しいコピーを返します。
        """
        return self._ui.chat_history() if self._ui is not None else {}

    def load_chat_history(self, channel: str, since: datetime | None = None,
                          until: datetime | None = None, *,
                          callback: Callable[[dict | None, str], None]) -> bool:
        """チャンネルと期間を指定して、サーバーから履歴を読み込む。

        channel: ルーム ID ("!...") か channel_pivot の値。重複時は一覧の最も上。
        since / until: この日時以降・以前 (両端を含む)。None はそれぞれ最初から・最新まで。
            タイムゾーンの無い datetime は、この PC の時刻とみなします。

        読み込みは非同期です。終わると GUI スレッドで callback(result, error) を 1 回呼びます。
        成功なら result は chat_history() の 1 チャンネル分に "room_id" を加えた dict で error は ""、
        失敗なら result は None で error に理由が入ります。
        未ログイン・チャンネルが見つからない場合は False を返し、callback は呼びません。
        """
        if not isinstance(channel, str):
            raise TypeError("channel は str で指定してください")
        if not all(t is None or isinstance(t, datetime) for t in (since, until)):
            raise TypeError("since / until は datetime で指定してください")
        since_ms = int(since.timestamp() * 1000) if since else 0
        until_ms = until.timestamp() * 1000 if until else float("inf")
        if since_ms > until_ms:
            raise ValueError("since は until 以前にしてください")
        ch = self._ui.find_channel(channel) if self._ui is not None else None
        if ch is None:
            return False
        self._request_seq += 1
        self._requests[self._request_seq] = (ch, since_ms, until_ms, callback)
        self._backend.load_range(self._request_seq, ch.room_id, since_ms)
        return True

    def _on_range_loaded(self, request_id: int, events: list, error: str) -> None:
        request = self._requests.pop(request_id, None)
        if request is None:
            return      # ログアウト時に通知済み
        ch, since_ms, until_ms, callback = request
        if error or self._ui is None:
            callback(None, error or "ログアウトしました")
        else:
            callback(self._ui.range_history(ch, events, since_ms, until_ms), "")

    # ==================================================================
    # 外部ウィジェット
    # ==================================================================
    def bottom_widget(self) -> QWidget | None:
        return self._bottom.widget()

    def set_bottom_widget(self, widget: QWidget | None) -> None:
        """入力欄の下に表示するウィジェットを差し替える (None で外す)。

        渡したウィジェットは ChatOpsWidget の子になり、一緒に破棄されます。
        外した方のウィジェットは削除されず、利用側に戻ります。
        """
        self._bottom.set_widget(widget)
        self._bottom.setVisible(self._ui is not None and widget is not None)

    def side_widget(self) -> QWidget | None:
        return self._side.widget()

    def set_side_widget(self, widget: QWidget | None) -> None:
        """チャット画面の右に表示するウィジェットを差し替える (None で外す)。"""
        self._side.set_widget(widget)
        self._side.setVisible(self._ui is not None and widget is not None)

    # ==================================================================
    # 画面の切り替え
    # ==================================================================
    def _show_login(self, error: str = "") -> None:
        if self._login is None:
            sess = session_store.load_session()
            self._login = LoginPage(sess.space_id if sess else "",
                                    ask_space=not self._backend.fixed_space)
            self._login.login_password.connect(self._backend.login_password)
            self._login.login_token.connect(self._backend.login_token)
            self._login.login_browser.connect(self._backend.login_browser)
            self._login.cancel_browser.connect(self._backend.cancel_browser_login)
            self._backend.browser_auth.connect(self._login.show_browser_auth)
            self._stack.addWidget(self._login)
        if error:
            self._login.set_error(error)
        self._stack.setCurrentWidget(self._login)

    def _show_ui(self) -> None:
        if self._ui is None:
            self._ui = ChatOpsUi(self._backend, self._bottom, self._side)
            self._ui.logout_finished.connect(self._on_logout)
            self._ui.channel_pivot_changed.connect(self._sync_pivot)
            self._stack.addWidget(self._ui)
        self._stack.setCurrentWidget(self._ui)
        self._sync_pivot()

    def _close_ui(self) -> None:
        if self._ui is None:
            return
        ui, self._ui = self._ui, None
        # 外部ウィジェットは次のログインでも使うので、画面と一緒に消えないよう引き取る
        for slot in (self._bottom, self._side):
            slot.setParent(self)
            slot.hide()
        self._stack.removeWidget(ui)
        ui.hide()
        ui.deleteLater()
        self._sync_pivot()
        requests, self._requests = self._requests, {}
        for *_, callback in requests.values():
            callback(None, "ログアウトしました")

    def _on_login_ok(self, _uid: str, _name: str) -> None:
        self._show_ui()
        if self._login is not None:
            self._stack.removeWidget(self._login)
            self._login.hide()
            self._login.deleteLater()
            self._login = None

    def _on_login_failed(self, message: str) -> None:
        self._show_login(message)
        self._close_ui()

    def _on_logout(self) -> None:
        self._show_login()
        self._close_ui()

    def _sync_pivot(self) -> None:
        value = self._ui.current_channel_pivot() if self._ui is not None else ""
        if value != self._pivot:
            self._pivot = value
            self.channel_pivot_changed.emit(value)
