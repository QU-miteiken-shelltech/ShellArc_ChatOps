"""ChatOps — Discord 風 Matrix クライアント (Python 3.13 / PySide6 / matrix-nio)

起動:  python main.py
"""

from __future__ import annotations

import sys

from PySide6.QtCore import QObject
from PySide6.QtWidgets import QApplication

from chat import session_store
from chat.matrix_backend import MatrixBackend
from ui.chatops_ui import ChatOpsUi
from ui.dialogs import LoginDialog
from ui.styles import APP_QSS


class AppController(QObject):
    """ログイン画面とメイン画面 (ChatOpsUi) の切り替えを担当する。"""

    def __init__(self, app: QApplication):
        super().__init__()
        self.app = app
        self.backend = MatrixBackend()
        self.ui: ChatOpsUi | None = None
        self.login: LoginDialog | None = None
        self.backend.login_succeeded.connect(self._on_login_ok)
        self.backend.login_failed.connect(self._on_login_failed)
        app.aboutToQuit.connect(self.backend.shutdown)

    def start(self) -> None:
        sess = session_store.load_session()
        if sess and sess.access_token:
            self._show_ui()
            self.backend.restore(sess)
        else:
            self._show_login()

    # ---- 画面切り替え ----
    def _show_login(self, error: str = "") -> None:
        if self.login is None:
            sess = session_store.load_session()
            self.login = LoginDialog(sess.space_id if sess else "")
            self.login.login_password.connect(self.backend.login_password)
            self.login.login_token.connect(self.backend.login_token)
            self.login.rejected.connect(self._on_login_closed)
        if error:
            self.login.set_error(error)
        self.login.show()
        self.login.raise_()

    def _show_ui(self) -> None:
        if self.ui is None:
            self.ui = ChatOpsUi(self.backend)
            self.ui.logout_finished.connect(self._on_logout)
        self.ui.show()

    # ---- バックエンドからの通知 ----
    def _on_login_ok(self, _uid: str, _name: str) -> None:
        # 先にメイン画面を出してからログイン画面を閉じる (ウィンドウ 0 枚で終了しないように)
        self._show_ui()
        if self.login is not None:
            self.login.rejected.disconnect(self._on_login_closed)
            self.login.close()
            self.login.deleteLater()
            self.login = None

    def _close_ui(self) -> None:
        if self.ui is not None:
            ui, self.ui = self.ui, None
            ui.close()
            ui.deleteLater()

    def _on_login_failed(self, message: str) -> None:
        self._show_login(message)   # 先にログイン画面を出す
        self._close_ui()

    def _on_logout(self) -> None:
        self._show_login()
        self._close_ui()

    def _on_login_closed(self) -> None:
        if self.ui is None:
            self.app.quit()


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName("ChatOps")
    app.setStyleSheet(APP_QSS)
    app.setQuitOnLastWindowClosed(True)
    controller = AppController(app)
    controller.start()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
