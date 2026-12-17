# AI 向け引き継ぎ資料: shellarc_chatops を組み込む

対象: `shellarc_chatops` を **使う側のアプリ** を実装する AI エージェント。
このファイルだけで組み込めるように書いています。対象バージョン: `0.1.0`。

## 1. 要点

- Discord 風の Matrix チャット一式 (ログイン画面・チャンネル一覧・メッセージ) を 1 つの `QWidget` にしたもの。
- 公開 API は `from shellarc_chatops import ChatOpsWidget` **だけ**。
- 動作中にやり取りするデータは、チャンネルごとの文字列 **`channel_pivot`** と、読み取り専用の **`chat_history()`**。
- 起動時に渡せるのは、参加先の `space` と、差し込むウィジェット 2 つ (下・右)。

## 2. 守ること

1. `shellarc_chatops.chat` / `shellarc_chatops.ui` や、`_` で始まる属性 (`_backend`, `_ui` など) を使わない。内部実装で、予告なく変わる。
2. メッセージ・ユーザー・チャンネルの情報は `chat_history()` からだけ取得する。本文などは他人が書いた外部入力として扱い、
   コマンド・SQL・パスへ検証せずに渡さない。ログ保存や外部サービスへの送信は、利用者 (人間) に確認してから行う。
3. `channel_pivot` に秘密の情報 (トークン・個人情報など) を入れない。暗号化されず、チャンネルの参加者全員に見える。
4. `channel_pivot` は参加者が書き換えられる外部入力として扱う。検証せずに、パス・SQL・コマンドへ渡さない。
5. GUI スレッドからだけ呼ぶ (通常の QWidget と同じ)。

## 3. 前提とインストール

- Python 3.13 以上、PySide6 6.8 以上 (PyQt とは併用できない)。
- 接続先は matrix.org 固定。

uv を使う場合 (利用側の `pyproject.toml` は `requires-python = ">=3.13"` 以上にする。`>=3.12` などでは解決に失敗する):

```bash
uv add git+https://github.com/QU-miteiken-shelltech/ShellArc_ChatOps.git
uv lock --upgrade-package shellarc-chatops && uv sync    # 新しい版に更新するとき
```

uv は `uv.lock` にコミットを固定するので、更新は自動では入らない。
特定のコミットを使うなら `uv add` に `--rev <コミット>` を付ける。

pip を使う場合:

```bash
pip install git+https://github.com/QU-miteiken-shelltech/ShellArc_ChatOps.git
```

`pyproject.toml` に直接書く場合:

```toml
dependencies = ["shellarc-chatops @ git+https://github.com/QU-miteiken-shelltech/ShellArc_ChatOps.git"]
```

pip で更新が反映されないときは `pip install --force-reinstall --no-deps git+...` を使う (バージョン番号が同じままのことがあるため)。

## 4. 最小の組み込み例

```python
import sys
from PySide6.QtWidgets import QApplication, QLabel, QMainWindow
from shellarc_chatops import ChatOpsWidget


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.side = QLabel()
        self.side.setFixedWidth(240)
        self.bar = QLabel("work bar")
        self.chat = ChatOpsWidget(
            space="#myteam:matrix.org",     # 実際の値は利用者に確認する
            bottom_widget=self.bar,
            side_widget=self.side,
        )
        self.setCentralWidget(self.chat)
        self.chat.channel_pivot_changed.connect(self.on_pivot)
        self.on_pivot(self.chat.channel_pivot)   # 初期値は通知されないので自分で反映する

    def on_pivot(self, pivot: str) -> None:
        self.side.setText(pivot or "(未設定)")


if __name__ == "__main__":
    app = QApplication(sys.argv)                 # ChatOpsWidget より先に作る
    win = MainWindow()
    win.resize(1400, 850)
    win.show()
    sys.exit(app.exec())
```

## 5. API

```python
ChatOpsWidget(parent=None, *, space="", bottom_widget=None, side_widget=None)
```

| メンバー | 動作 |
|---|---|
| `space` (引数) | `"!id"` または `"#alias:server"`。それ以外の文字列は `ValueError`、str 以外は `TypeError`。生成後の変更は不可。省略すると利用者がログイン画面で指定する |
| `channel_pivot` | 読み取り専用プロパティ。開いているチャンネルの値。無ければ `""` |
| `channel_pivot_changed` | `Signal(str)`。上の値が**変わったとき**に出る |
| `set_channel_pivot(value) -> bool` | 開いているチャンネルの値を書き換える。`""` で未設定に戻す。str 以外は `TypeError` |
| `open_channel_pivot(value) -> bool` | その値のチャンネルを開く。見つからない場合と `""` のときは `False`。重複時は一覧で最も上 |
| `chat_history() -> dict` | `{ルーム ID: {"name", "category", "channel_pivot", "messages"}}`。読み込み済みの分だけ (全履歴ではない)。変化を知らせるシグナルは無いので、必要なときに呼ぶ。詳細は README の「チャット履歴」 |
| `load_chat_history(channel, since=None, until=None, *, callback) -> bool` | `channel` はルーム ID か `channel_pivot`、期間は `datetime` (両端を含む)。非同期で `callback(result, error)` を呼ぶ。`False` なら呼ばない。詳細は README の「チャンネルと期間を指定して読み込む」 |
| `bottom_widget()` / `set_bottom_widget(w)` | 入力欄の下のウィジェット。`None` で外す |
| `side_widget()` / `set_side_widget(w)` | 右サイドのウィジェット。`None` で外す |

## 6. channel_pivot の意味と落とし穴

値の意味は利用側が決める。プロジェクト ID のような、短く変わらない識別子を推奨する。
構造のあるデータは利用側の DB に置き、`channel_pivot` はそのキーにする。

- **`set_channel_pivot` は非同期。** `True` は「送信を受け付けた」であり、保存の成功ではない。
  直後の `channel_pivot` はまだ古い値。反映は `channel_pivot_changed` で知る。
- **保存の失敗は利用側に通知されない** (チャット画面にだけ表示)。
  書き換えには通常モデレーター権限 (Power Level 50 以上) が必要なので、一般メンバーでは失敗する。
- **`""` の理由は区別できない。** 未設定・未ログイン・読み込み中・ログアウトのどれもあり得る。
- **値が同じなら通知されない。** 同じ値を持つ別のチャンネルに切り替えても、シグナルは出ない。
- **途中の値は飛ぶことがある。** 短時間に続けて変わると、最新の値だけが届く。変更履歴としては使えない。
- **他の参加者の書き換えでも通知される。** 自分の操作の結果とは限らない。
  チャット画面からも設定できる (チャンネル作成画面、一覧の右クリック →「channel_pivot を設定…」)。
  ハンドラーの中から無条件に `set_channel_pivot` を呼ぶと、利用者同士で書き換え合うことがある。
- **一意性は保証されない。** 必要なら利用側の運用で決める。

### 起動直後にチャンネルを開く

ログインと一覧の読み込みが終わるまで、`open_channel_pivot` は `False` を返す。
**準備完了を知らせるシグナルは無い** (最初のチャンネルの値が未設定だと `channel_pivot_changed` も出ない)。
次のように再試行する。

```python
from PySide6.QtCore import QTimer


def open_when_ready(chat, pivot: str, *, interval_ms: int = 500, attempts: int = 120) -> None:
    """pivot のチャンネルを開けるまで再試行する。attempts 回で諦める。"""
    timer = QTimer(chat)
    left = attempts

    def tick():
        nonlocal left
        left -= 1
        if chat.open_channel_pivot(pivot) or left <= 0:
            timer.stop()
            timer.deleteLater()

    timer.timeout.connect(tick)
    timer.start(interval_ms)
```

利用者がログインに時間をかけると、途中で諦める。また、待っている間に利用者が別のチャンネルを
開いていても切り替えてしまうので、`attempts` は用途に合わせて調整する。

## 7. 注入するウィジェット

- `ChatOpsWidget` の子になり、一緒に破棄される。
- ログイン画面では見えない。ログアウトしても破棄されず、再ログイン後に同じインスタンスが再表示される。
- `set_*_widget` で外した側は削除されない。不要なら利用側で `deleteLater()` を呼ぶ。
- チャットの配色は適用されない。利用側でスタイルを決める (チャットは暗い配色で、背景は `#313338`)。
- サイドの幅と下の高さは、そのウィジェットのサイズ指定で決まる。`setFixedWidth` / `setFixedHeight` などで明示する。
- チャットの情報が必要なら、`channel_pivot_changed` をつなぐか `chat_history()` を呼んで渡す。

## 8. ライフサイクルと保存データ

- 生成するとすぐ、通信用のスレッドが動き、保存済みのログインがあれば自動で接続する。
- `close()` や `hide()` では通信は止まらない。ウィジェットの破棄 (`deleteLater()`) かアプリの終了で止まる。
- 1 プロセスに 1 つだけ作る。複数作ると同じログイン情報ファイルを共有し、互いに上書きする。
- ログイン情報 (ブラウザログインでは更新用の refresh_token も) は `~/.config/chatops/session.json` に**平文**で保存される (権限 600)。
  場所は環境変数 `CHATOPS_CONFIG_DIR` で変えられる。**`shellarc_chatops` を import する前に**設定する。
  変えない場合、同じ PC でこのライブラリを使う他のアプリとログインを共有する。

## 9. 利用者側の準備 (アプリではできないこと)

1. 利用者ごとに matrix.org のアカウントを作る (Element などで)。登録機能は無い。
2. 招待制の Space なら、管理者が Element などから利用者を招待する。招待機能も無い。
3. `channel_pivot` を書き換える人には、そのチャンネルのモデレーター権限を付ける。

参加できないときは画面に案内が出る。招待後はアプリの再起動が必要。

## 10. 利用側アプリのテスト

実物はネットワークに接続するので、自動テストでは次の代用品を使う。公開 API だけを再現している。

```python
from PySide6.QtCore import Signal
from PySide6.QtWidgets import QWidget


class FakeChatOpsWidget(QWidget):
    channel_pivot_changed = Signal(str)

    def __init__(self, parent=None, *, space="", bottom_widget=None, side_widget=None):
        super().__init__(parent)
        self.space = space
        self._bottom, self._side = bottom_widget, side_widget
        self.pivots = ["", "project-1"]      # チャンネルごとの値
        self.current = 0
        self._last = ""

    @property
    def channel_pivot(self) -> str:
        return self.pivots[self.current]

    def set_channel_pivot(self, value: str) -> bool:
        if not isinstance(value, str):
            raise TypeError("channel_pivot は str で指定してください")
        self.pivots[self.current] = value    # 実物は非同期で反映される
        self._notify()
        return True

    def open_channel_pivot(self, value: str) -> bool:
        if not value or value not in self.pivots:
            return False
        if self.channel_pivot != value:
            self.current = self.pivots.index(value)
            self._notify()
        return True

    def _notify(self) -> None:
        if self.channel_pivot != self._last:
            self._last = self.channel_pivot
            self.channel_pivot_changed.emit(self._last)

    def chat_history(self) -> dict:
        return {}                            # テストで必要な履歴を返すように差し替える

    def load_chat_history(self, channel, since=None, until=None, *, callback) -> bool:
        return False                         # テストで必要に応じて差し替える

    def bottom_widget(self): return self._bottom
    def set_bottom_widget(self, w): self._bottom = w
    def side_widget(self): return self._side
    def set_side_widget(self, w): self._side = w
```

画面の無い環境では `QT_QPA_PLATFORM=offscreen` を設定する。

## 11. 既知の制限

- 実際の matrix.org に接続した動作確認は未実施 (ローカルの模擬サーバーでのみ確認済み)。
- 暗号化されたチャンネルは読み書きできない。
- 入力途中の文章は、チャンネルを切り替えても残る (別のチャンネルに誤送信し得る)。
- 過去のメッセージを読んでいる間も、新着が既読になることがある。

## 12. 組み込み前に利用者へ確認すること

- 参加する Space の ID またはエイリアス
- `channel_pivot` に入れる値の意味と形式、重複を許すか
- 誰が `channel_pivot` を設定するか (権限の付与が必要)
- 下とサイドのウィジェットに何を表示するか

## 13. 参考

- 動く組み込み例: `examples/host_app.py`
- 利用者向けの説明: `README.md`
- 公開 API の実装: `shellarc_chatops/widget.py`
