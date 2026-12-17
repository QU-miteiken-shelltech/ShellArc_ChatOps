# ShellArc ChatOps — 組み込み用 Matrix チャットウィジェット

Discord に似せた Matrix クライアントを、1 つの `QWidget` として PySide6 アプリに組み込めるライブラリです。
Python 3.13 以上 / PySide6 / **matrix-nio**。接続先は **matrix.org 公式サーバー** 固定です。

## インストール

```bash
uv add git+https://github.com/QU-miteiken-shelltech/ShellArc_ChatOps.git
# または
pip install git+https://github.com/QU-miteiken-shelltech/ShellArc_ChatOps.git
```

## 使い方

```python
from shellarc_chatops import ChatOpsWidget

chat = ChatOpsWidget(
    space="#myteam:matrix.org",        # 参加する Matrix Space (ID でも可)
    bottom_widget=MyWorkBar(),
    side_widget=MySideBar(),
)
main_window.setCentralWidget(chat)

chat.channel_pivot_changed.connect(on_pivot)   # on_pivot(pivot: str)
chat.set_channel_pivot("project-42")           # 開いているチャンネルに設定
chat.open_channel_pivot("project-42")          # その値のチャンネルを開く
```

`QApplication` を作ったあとに生成してください。ログイン画面もこのウィジェットの中に表示されます。

| API | 内容 |
|---|---|
| `channel_pivot` (読み取り専用) | 開いているチャンネルの値。未設定・未ログインなら `""` |
| `channel_pivot_changed(str)` | 上の値が変わったときのシグナル (チャンネル切り替え・書き換え・ログアウト)。短時間の連続変更は最新の値にまとまることがある |
| `set_channel_pivot(value) -> bool` | 開いているチャンネルの値を書き換える。`""` で未設定に戻す。チャンネルを開いていなければ `False` |
| `open_channel_pivot(value) -> bool` | その値を持つチャンネルを開く。見つからなければ `False`。重複時は一覧の最も上 |
| `chat_history() -> dict` | チャンネルごとのチャット履歴 (読み取り専用)。下の「チャット履歴」を参照 |
| `load_chat_history(channel, since, until, callback=...) -> bool` | チャンネルと期間を指定してサーバーから読み込む |
| `bottom_widget()` / `set_bottom_widget(w)` | 入力欄の下のウィジェット。`None` で外す |
| `side_widget()` / `set_side_widget(w)` | 右サイドのウィジェット。`None` で外す |

公開 API はこれだけです。`shellarc_chatops.chat` / `shellarc_chatops.ui` は内部実装で、予告なく変わります。

### space (参加する Space)

`space` に Space の ID (`!...`) かエイリアス (`#name:server`) を渡すと、常にその Space を開きます。
ログイン画面に Space の入力欄は出ず、Space の自動作成もしません。生成後の変更はできません。

- 利用者には matrix.org のアカウントが必要です。このライブラリに登録機能は無いので、Element などで作成してください。
- 招待制の Space では、事前に Element などから利用者を招待しておく必要があります。
  参加できない場合は画面に表示されます (Space は作成されません)。
- 省略すると、利用者がログイン画面で指定します。

### channel_pivot

チャンネルごとに 1 つ持つ文字列で、ライブラリと利用側アプリの両方が読み書きできるデータです。
値の意味は利用側が決めます (プロジェクト ID など)。ライブラリは解釈しません。

- Matrix ルームの state `org.chatops.channel_pivot` に保存され、**そのチャンネルの参加者全員に共有**されます。
  暗号化されないので、秘密の情報は入れないでください。
- チャンネル作成画面の「channel_pivot (任意)」欄で、作成時に設定できます。
  作成後は、チャンネル一覧で右クリック →「channel_pivot を設定…」から変更できます (Space のモデレーター以上)。
- 書き換えには通常 Power Level 50 以上 (モデレーター) が必要です。失敗した場合はチャット画面に表示されます。
- `set_channel_pivot` はサーバー経由で反映されます。反映されると `channel_pivot_changed` が届きます。

### チャット履歴

`chat.chat_history()` は、呼んだ時点の履歴を dict で返します。未ログイン・読み込み前は `{}` です。

```python
{
    "!roomid:matrix.org": {
        "name": "一般", "category": "テキストチャンネル", "channel_pivot": "project-42",
        "messages": [   # 古い順
            {"id": "$...", "sender": "@alice:matrix.org", "sender_name": "Alice",
             "timestamp": 1797500000000, "body": "こんにちは", "msgtype": "m.text",
             "reply_to": None, "edited": False, "encrypted": False,
             "attachments": [], "reactions": {"👍": ["@bob:matrix.org"]}},
        ],
    },
}
```

- キーはルーム ID です (チャンネル名は重複できるため)。`category` はカテゴリーが無ければ `None`。
- **読み込み済みの分だけ**が入ります。起動時は各チャンネルの直近のみで、チャット画面で上にさかのぼると増えます。
- 送信中・送信失敗のメッセージと、この端末だけに表示するメッセージは含みません。
- `attachments` は名前・種類・サイズ・`mxc_url` だけで、ファイルの中身は含みません。

#### チャンネルと期間を指定して読み込む

```python
from datetime import datetime

def on_loaded(result, error):
    if error:
        print(error)
        return
    for m in result["messages"]:      # 期間内のメッセージ (古い順)
        print(m["sender_name"], m["body"])

chat.load_chat_history(
    "project-42",                     # ルーム ID か channel_pivot
    datetime(2026, 12, 1),            # いつから (省略で最初から)
    datetime(2026, 12, 15, 23, 59, 59),  # いつまで (省略で最新まで)
    callback=on_loaded,
)
```

- 読み込み済みかどうかに関係なく、サーバーから取得します。チャット画面の表示は変わりません。
- 非同期です。終わると `callback(result, error)` が 1 回呼ばれます。`result` は上の 1 チャンネル分に `"room_id"` を加えた dict です。
- 両端の日時を含みます。`datetime(2026, 12, 15)` はその日の 0 時なので、その日を丸ごと含めるには上のように時刻を指定します。
- 未ログインやチャンネルが見つからない場合は `False` を返し、`callback` は呼ばれません。
- 最新から `since` までさかのぼるので、古い期間や `since` 省略では時間がかかります。

### 注入したウィジェット

- `ChatOpsWidget` の子になり、一緒に破棄されます。差し替えで外した方は削除されません。
- ログイン画面では表示されません。ログアウトしても破棄されず、再ログイン後にまた表示されます。
- チャット画面のスタイルは適用されません。見た目は利用側で決めてください。
- サイドの幅と下の高さは、注入したウィジェットのサイズ指定に従います。

組み込み例: [`examples/host_app.py`](examples/host_app.py)
AI エージェントに組み込みを任せる場合は [`docs/AI_HANDOFF.md`](docs/AI_HANDOFF.md) を渡してください。

## 開発・単体起動

```bash
python3.13 -m venv .venv && source .venv/bin/activate
pip install -e ".[test]"
python -m shellarc_chatops        # 単体のチャットアプリとして起動
python examples/host_app.py       # 組み込み例
python -m pytest tests
```

## 機能

| 機能 | 使い方 |
|---|---|
| メッセージ | Enter で送信、Shift+Enter で改行。`**太字**` `*斜体*` `__下線__` `~~取消~~` `` `コード` `` ```` ```ブロック``` ```` `\|\|スポイラー\|\|` `> 引用` に対応 |
| メンション | `@` を入力すると候補 (メンバー / ロール / @everyone) が出る。↑↓ で選択、Enter/Tab で確定。名前クリック → 「メンションする」でも可 |
| ロール | サーバー名 ▾ → 「ロールの管理」。名前・色・権限 (Power Level)・メンション可否・メンバー割り当て・並べ替え |
| リアクション | メッセージにマウスを乗せて 😀、右クリックメニュー、既存リアクションのクリックで付け外し |
| 返信 | ホバーの ↩ / 右クリック → 返信。「@ オン/オフ」で相手への通知を切替。返信プレビューのクリックで元メッセージへジャンプ |
| チャンネル作成 | サーバー名 ▾ → 「チャンネルを作成」、またはカテゴリー見出しの ＋ |
| 一括作成 | サーバー名 ▾ →「Python で一括作成」。`make_channel(display, pivot="", topic="", category=None)` を呼ぶ Python を入力し、一覧を確認してから作成 (一度に 500 件まで)。途中で中止できる |
| カテゴリー作成 | サーバー名 ▾ → 「カテゴリーを作成」。見出しクリックで折りたたみ |
| ファイル | ⊕ ボタン / ドラッグ&ドロップで添付。画像はサムネイル表示、クリック / ⬇ で保存 |
| その他 | 未読・メンション数バッジ、既読マーカー送信、連続投稿のまとめ表示、日付区切り、送信失敗時の再送信、メッセージ削除 |

作成・ロール管理は Power Level 50 以上 (モデレーター) のときだけメニューが有効になります。

## ファイル構成

```
shellarc_chatops/
  widget.py              ChatOpsWidget (公開 API)・ログインとチャットの切り替え
  __main__.py            単体起動
  ui/                    チャット画面の部品 (chatops_ui.py が全体の配置と配線)
  chat/                  Matrix 通信・データ管理
examples/host_app.py     組み込み例
tests/                   単体テスト
```

## 設計上の判断 (Discord の概念 → Matrix)

| Discord | このクライアントでの実装 | 理由 |
|---|---|---|
| サーバー (1 つ) | Matrix **Space** 1 つ | Matrix 標準のグループ化手段 |
| カテゴリー | ルート Space 直下の **サブ Space** | Element / Cinny と同じ方式なので他クライアントでも同じ構造に見える |
| テキストチャンネル | Space の子ルーム (参加ルール `restricted` = Space メンバーなら参加可) | Discord の「サーバーにいれば全チャンネルが見える」に近づけるため。未参加のチャンネルには自動参加 |
| ロール | Space の独自 state イベント `org.chatops.roles` + Power Level 同期 | Matrix にロールが無いため。他クライアントでは色やロール名は見えないが、権限 (Power Level) は効く |
| @ロール メンション | ロール所持者全員を `m.mentions.user_ids` に展開 + `org.chatops.role_mentions` | 他クライアントでも所持者に通知が届く |
| @everyone | `m.mentions.room = true` | Matrix 標準 |
| (なし) `channel_pivot` | ルームの独自 state イベント `org.chatops.channel_pivot` | 参加者全員で共有し、どの端末でも同じ値にするため |
| 返信 / リアクション | `m.in_reply_to` / `m.reaction` | Matrix 標準 (返信フォールバック引用は仕様 v1.13 に従い付けない) |

**どの Space を使うか**: `ChatOpsWidget(space=...)` の指定が最優先です。指定が無ければ、ログイン画面で ID / `#エイリアス` を指定するとそこに参加します。空欄なら
アカウントデータ `org.chatops.server` に記録された前回の Space、それも無ければ初回のみ
「○○ のサーバー」Space と「テキストチャンネル / #一般」を自動作成します (UI にサーバー作成機能はありません)。

**ロールと権限の注意**: ロールを保存すると、割り当てたユーザーの Power Level が
「所持ロールの最大値」に上書きされます (ロールを外すと 0 に戻ります)。
自分自身と、自分以上の Power Level を持つ人は変更しません。

## トラブルシューティング

**`CERTIFICATE_VERIFY_FAILED: unable to get local issuer certificate`**
Python が CA 証明書を見つけられていません。`pip install -U certifi` で解消します (`shellarc_chatops/chat/tls.py` が OS 標準 + certifi の CA を読み込みます)。
macOS の python.org 版なら「/Applications/Python 3.13/Install Certificates.command」の実行でも直ります。
社内プロキシ等で独自 CA が必要な場合は、環境変数 `CHATOPS_CA_FILE` にその CA ファイルのパスを指定してください。

## 制限事項

- **E2EE (暗号化) 非対応**: matrix-nio の暗号化には libolm が必要なため。暗号化ルームのメッセージは
  「🔒 暗号化されたメッセージ」と表示され、そのルームへの送信はブロックします (平文漏れ防止)。
  作成するチャンネルは非暗号化です。
- ログインは、ブラウザ (推奨)・パスワード・アクセストークンの 3 通り。ブラウザログインはトークンを自動で更新し、
  ログアウトするまで同じ端末ではログインしたままになります (サーバー側でそのセッションを削除した場合を除く)。
  アクセストークン欄は、数分で失効する `mat_` で始まるトークンを受け付けません。
- アクセストークンと refresh_token は `~/.config/chatops/session.json` に平文保存されます (権限 600)。
- アバター画像は読み込まず、色付きイニシャルで表示します。
- メッセージの編集は「受信して (編集済み) 表示」のみで、送信側の編集機能はありません。
- 同期が長時間途切れた場合の履歴の隙間 (limited timeline) は埋めません。
- スポイラーは背景と同色で表示し、テキスト選択で読めます (クリックでの表示切替は無し)。
- 一括作成に入力した Python は、その PC で制限なく実行されます (サンドボックスではありません)。
  信頼できないコードを貼り付けないでください。
