# ShellArc ChatOps はじめに

このリポジトリを初めて見る人向けの案内です。「何をするものか」「どういう作りか」「どこから読めばいいか」をまとめています。

## これは何か

**Discord 風のチャット画面を、自分の PySide6 アプリに部品として組み込めるライブラリ**です。
ログイン画面、チャンネル一覧、メッセージ表示までの全部が、`ChatOpsWidget` という 1 つの `QWidget` に入っています。
チャットの通信には [Matrix](https://matrix.org/) を使うので、自前のサーバーは要りません (接続先は matrix.org 固定)。

```
┌──────────────┬──────────────────────────┬──────────────┐
│              │ # チャンネル名              │              │
│  チャンネル   ├──────────────────────────┤  利用側の     │
│  一覧         │  メッセージ                │  ウィジェット  │
│              ├──────────────────────────┤  (右サイド)   │
│              │  入力欄                   │              │
│              │  利用側のウィジェット (下)    │              │
└──────────────┴──────────────────────────┴──────────────┘
```

「プロジェクトごとのチャンネルで話しながら、横にそのプロジェクトのタスクを表示する」といったアプリを作る用途を想定した構造です。

## 覚えることは 3 つ

1. **`space`**: どのチームのチャットにつなぐか (Matrix Space の ID かエイリアス)。
2. **ウィジェットの差し込み**: 入力欄の下 (`bottom_widget`) と右 (`side_widget`) に、自分のウィジェットを置ける。
3. **`channel_pivot`**: チャンネルごとに 1 つ持てる文字列。プロジェクト ID などを入れておき、「今どのチャンネルを見ているか」とアプリ側のデータを結び付ける。

このほかに、チャンネルごとのチャット履歴を `chat.chat_history()` で dict として読み取れます (読み込み済みの分だけ)。チャンネルと期間を指定してサーバーから読み込むには `chat.load_chat_history()` を使います。

```python
from shellarc_chatops import ChatOpsWidget

chat = ChatOpsWidget(space="#myteam:matrix.org", side_widget=my_task_panel)

# チャンネルが切り替わったら、そのプロジェクトのタスクを出す
chat.channel_pivot_changed.connect(my_task_panel.show_project)

# アプリ側から、プロジェクト 42 のチャンネルを開く
chat.open_channel_pivot("project-42")
```

## できること

- メッセージの送受信 (簡易 Markdown、返信、リアクション、削除)
- ユーザー / ロール / @everyone へのメンション
- ファイル添付、画像のサムネイル表示
- チャンネルとカテゴリーの作成、Python スクリプトによるチャンネルの一括作成
- 色と権限を持つ Discord 風のロール
- 未読数・メンション数のバッジ

## Discord と Matrix の対応

見た目は Discord ですが、中身は Matrix です。この対応を知っているとコードが読みやすくなります。

| 画面上の概念 | Matrix での実体 |
|---|---|
| サーバー | ルート Space |
| カテゴリー | ルート Space 直下のサブ Space |
| チャンネル | ルーム |
| ロール | 独自 state `org.chatops.roles` + Power Level |
| `channel_pivot` | ルームの独自 state `org.chatops.channel_pivot` |

## コードの構造

大きく 3 層です。

```
widget.py   公開 API。ログイン画面とチャット画面を切り替える
   │
   ├── ui/     画面 (PySide6)。UI スレッドで動く
   │
   └── chat/   Matrix 通信とデータ管理 (matrix-nio)。通信は専用スレッドの asyncio
```

UI から通信へは `asyncio.run_coroutine_threadsafe`、通信から UI へは Qt シグナルで渡します。

### `shellarc_chatops/chat/`

| ファイル | 役割 |
|---|---|
| `matrix_backend.py` | 中心。クライアント、同期ループ、送受信 |
| `space_service.py` | サーバー / カテゴリー / チャンネルと Space の対応付け |
| `role_service.py`, `power.py` | ロールと権限 (Power Level) |
| `send_handler.py`, `mention.py` | 送信の流れと、送信内容の組み立て |
| `event_parser.py`, `models.py` | 受信イベントの解釈と、データ構造 |
| `timeline_store.py` | チャンネルごとのメッセージ保持 |
| `formatting.py` | Markdown 変換、受信 HTML のサニタイズ |
| `chat_override.py` | その端末にだけ表示するローカルメッセージ |
| `bulk_script.py` | 一括作成用スクリプトの実行 |
| `media_cache.py` | 画像サムネイルのキャッシュ |
| `oauth.py` | ブラウザログインとトークンの自動更新 |
| `session_store.py`, `config.py`, `tls.py` | ログイン情報の保存、定数、証明書の設定 |

### `shellarc_chatops/ui/`

| ファイル | 役割 |
|---|---|
| `chatops_ui.py` | 中心。部品の配置と、`chat/` との配線 |
| `channel_view.py`, `channel_chip.py` | 左のチャンネル一覧と、その 1 行 |
| `chat_area.py`, `msg_widget.py` | メッセージの流れと、その 1 件 |
| `msg_type_bar.py`, `emoji_picker.py` | 入力欄、絵文字ピッカー |
| `dialogs.py` | ログイン、チャンネル作成、ロール管理など |
| `common.py`, `styles.py` | 共通部品、配色とスタイルシート |

## 動かしてみる

Python 3.13 以上と、matrix.org のアカウントが必要です。

```bash
python3.13 -m venv .venv && source .venv/bin/activate
pip install -e ".[test]"

python -m shellarc_chatops        # 単体のチャットアプリとして起動
python examples/host_app.py       # 組み込んだ状態の例
python -m pytest tests            # テスト
```

## コードを読む順番

1. `examples/host_app.py`: 使う側から見た姿 (約 60 行)
2. `shellarc_chatops/widget.py`: 公開 API の全部 (約 200 行)
3. `shellarc_chatops/ui/chatops_ui.py`: 画面と通信がどうつながるか
4. `shellarc_chatops/chat/matrix_backend.py`: Matrix との通信

## 先に知っておくとよい注意点

- **暗号化 (E2EE) には非対応**です。暗号化ルームは読み書きできません。
- **アクセストークンと更新用の refresh_token は平文で保存**されます (`~/.config/chatops/session.json`、権限 600)。
- **`channel_pivot` は参加者全員に見え、暗号化もされません**。秘密の情報は入れないでください。
- **一括作成の Python はサンドボックスなしで実行**されます。信頼できないコードを貼らないでください。
- **実際の matrix.org での動作確認は未実施**です (ローカルの模擬サーバーでのみ確認済み)。

## 関連ドキュメント

| 読みたいこと | ファイル |
|---|---|
| 詳しい使い方、機能一覧、制限事項 | [README.md](README.md) |
| 自分のアプリへの組み込みを AI に任せたい | [docs/AI_HANDOFF.md](docs/AI_HANDOFF.md) |
