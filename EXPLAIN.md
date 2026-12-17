# 実装の説明

このリポジトリに Claude が加えた実装を、コードを読む人・直す人向けに説明します (対象: `e14ce7c`)。
使い方は [README.md](README.md)、組み込む側の注意点は [docs/AI_HANDOFF.md](docs/AI_HANDOFF.md) を見てください。

## 1. 担当した範囲

Matrix クライアント本体 (メッセージの送受信・表示、ロール、Space とチャンネルの対応付けなど) は**元からあったもの**です。
Claude が加えたのは次の部分です。

| 内容 | コミット | 主な場所 |
|---|---|---|
| 不具合の修正 | `6f64614` (元のコードと同じコミット) | `chat/` 全般、`ui/chatops_ui.py` |
| ライブラリ化・ウィジェットの注入・`channel_pivot` | `42da940` | `widget.py`, `chat/matrix_backend.py`, `ui/chatops_ui.py` |
| 作成画面の `channel_pivot` 欄 | `0677788` | `ui/dialogs.py`, `chat/space_service.py` |
| Space の注入 | `ff0d018` | `widget.py`, `chat/matrix_backend.py` |
| 既存チャンネルの `channel_pivot` 設定 | `98d1afd` | `ui/channel_chip.py`, `ui/dialogs.py` |
| Python による一括作成 | `e14ce7c` | `chat/bulk_script.py`, `ui/dialogs.py` |

パスはすべて `shellarc_chatops/` からの相対です。

## 2. 全体の構造

```
利用側アプリ
   │  起動時: space, bottom_widget, side_widget
   │  動作中: channel_pivot だけ
   ▼
ChatOpsWidget (widget.py)          公開 API。ログイン画面とチャット画面を切り替える
   ├─ LoginPage (ui/dialogs.py)
   ├─ ChatOpsUi (ui/chatops_ui.py)  画面部品の配置と、シグナルの配線
   ├─ _Slot × 2                     注入されたウィジェットを入れる枠
   └─ MatrixBackend (chat/matrix_backend.py)
         └─ 専用スレッドの asyncio ループ ── matrix.org
```

スレッドは 2 つです (元からの設計)。

- **UI → 通信:** `MatrixBackend.submit()` がコルーチンを通信スレッドに渡します。
- **通信 → UI:** Qt シグナルで戻します。スレッドをまたぐと自動でキューに入り、UI スレッドで処理されます。

## 3. ライブラリ化

### 公開 API を 1 クラスに絞った
`shellarc_chatops/__init__.py` が公開するのは `ChatOpsWidget` だけです。元は `chat` と `ui` という
トップレベルのパッケージでしたが、名前が一般的で利用側と衝突しやすいため、1 つのパッケージの中に移しました。
`__getattr__` で遅延 import しているのは、Qt を使わない部分だけを import できるようにするためです。

### アプリ全体への影響をなくした
単体アプリだったときの処理のうち、組み込むと困るものを変えました。

- 起動と画面の切り替えは、`main.py` の `AppController` から `ChatOpsWidget` に移しました。
- ログインは別ウィンドウのダイアログをやめ、`QStackedLayout` の 1 ページにしました。
  ログイン画面を閉じるとアプリごと終了する処理も無くなりました。
- スタイルシートは `QApplication` ではなく、`chat_pane` と `channel_view` と `LoginPage` にだけ当てます。
  `QPushButton` などへの指定が、利用側や注入されたウィジェットに漏れないようにするためです。
  ダイアログとメニューは `chat_pane` を親にしてスタイルを引き継ぎます。**新しいダイアログもこの形にしてください。**
- メンション候補は、利用側のウィンドウではなくチャット画面の中に重ねます。

### 通信の停止
`destroyed` と `aboutToQuit` の両方で `shutdown()` を呼びます。2 回呼ばれ得るので `_closed` で 1 回に制限しています。

## 4. ウィジェットの注入

`ChatOpsUi` はログアウトのたびに破棄し、ログイン時に作り直します。注入されたウィジェットをその子にすると、
一緒に消えてしまいます。そこで `_Slot` という枠を `ChatOpsWidget` が持ち、次のように受け渡します。

1. ログイン時: `ChatOpsUi` のレイアウトに枠を入れる。
2. ログアウト時: `_close_ui()` が、画面を破棄する**前に**枠を引き取って隠す。
3. 再ログイン時: 同じ枠を新しい画面に入れる。

## 5. channel_pivot

### 保存場所
ルームの state `org.chatops.channel_pivot` に `{"channel_pivot": "..."}` として保存します。
参加者全員・全端末で同じ値になり、変更が通常の同期で届くためです。

### 値の流れ

```
set_channel_pivot("x")
  → MatrixBackend.set_channel_pivot()   サーバーに保存
  → 同期で state が届く → _process_sync() → _update_pivot()
  → backend.channel_pivot_changed(room_id)
  → ChatOpsUi   開いているチャンネルなら通知
  → ChatOpsWidget._sync_pivot()   前回と違うときだけ channel_pivot_changed(value)
```

判断した点:

- **保存した時点では画面を変えず、同期で戻った値だけを正とします。** 他人の変更も自分の変更も同じ経路になり、
  保存に失敗したときに元へ戻す処理が要りません。代わりに、反映には少し時間がかかります。
- **連続した保存は `_pivot_lock` で順番に送ります。** 並行して送ると、後の値が先に保存され得るためです。
- **一覧の取得中に届いた変更を失わないよう、** `refresh_structure()` は通知の直前に `_pivots` から値を入れます。
- **文字列以外の値は未設定 (`""`) として扱います。** 他のクライアントが不正な値を書ける可能性があるためです。
- **通知は最新の値にまとまることがあります。** 変更履歴ではなく、現在の状態を伝えるものです。

### 設定する 3 つの経路

| 経路 | 仕組み |
|---|---|
| チャンネル作成画面・一括作成 | `create_channel()` が `initial_state` に含める。作成と同時なので、値だけ欠けることがない |
| 一覧の右クリック (`ChannelPivotDialog`) | 既存チャンネルの state を書き換える |
| `ChatOpsWidget.set_channel_pivot()` | 同上 (開いているチャンネルのみ) |

## 6. Space の注入

`ChatOpsWidget(space=...)` の値を `MatrixBackend.fixed_space` として持ちます。指定時の違い:

- `resolve_or_bootstrap()` ではなく `join_space()` を使います。参加できなくても Space を自動作成しません。
- 保存済みセッションの Space より優先し、ログイン画面の入力欄を隠します。
- アカウントデータとセッションに Space を記録しません。利用者が単体起動で選んだ Space を上書きしないためです。

## 7. Python による一括作成

```
BulkCreateDialog → run_script() → 一覧を確認 → MatrixBackend.create_channels()
                   (通信しない)                  (1 件ずつ作成)
```

- **実行と作成を分けました。** スクリプト内の `make_channel()` は一覧に追加するだけです。
  作成したチャンネルはアプリから削除できないので、必ず確認を挟みます。コードを変えると確認からやり直しです。
- **無限ループ対策:** `sys.settrace` で経過時間を見て、5 秒で止めます。止める例外は `BaseException` の
  派生なので、スクリプトの `except Exception` では捕まりません。
- **1 件ずつ順に作る理由:** 並び順を保ち、失敗した位置を明確にするためです。回数制限 (429) は nio が待って再送します。
- **中止・ログアウト:** 1 件ごとに確認して止めます。

**これはサンドボックスではありません。** 入力したコードは、アプリと同じ権限で動きます。
`settrace` は Python の行ごとに働くので、`time.sleep()` などの 1 回の長い呼び出しは途中で止められず、その間は画面も固まります。

## 8. 修正した主な不具合

| 症状 | 対応 |
|---|---|
| オフラインで起動すると保存済みログインが消える | 401 のときだけ消す。通信障害は `_retry_transient()` で再試行 |
| サーバーの一時エラーで Space が新しく作られ得る | アカウントデータが 404 のときだけ「記録なし」とみなす |
| 再ログイン後に前の状態が残る | `_reset_state()` に集約 |
| 型のおかしいメッセージ 1 件で、同時に取得した分も失われる | `event_parser.py` で値の型を確認 |
| 履歴の取得で例外が出ると「読み込み中」のまま | 例外も `history_failed` で通知 |
| DM の新着のたびにチャンネル一覧を作り直す | `_known_rooms` に無いルームのときだけ作り直す |
| `a__b__c` を含む URL が壊れる | `_protect_urls()` で先に退避してから装飾を変換 |
| 後から来た返信のプレビューが「読み込み中」のまま | 取得済みの返信先を `_fetched_replies` に保持 |
| 画面の作成前に届いたチャンネル一覧を取りこぼす | `ChatOpsUi.__init__` の最後で `backend.structure` を反映 |

## 9. テスト

```bash
pip install -e ".[test]" && python -m pytest tests
```

| ファイル | 内容 |
|---|---|
| `tests/test_core.py` | 変換・整形・タイムライン (元からの 15 件 + 修正の回帰テスト 3 件) |
| `tests/test_widget.py` | 公開 API、注入したウィジェットの寿命、スタイルの漏れ、各ダイアログ (7 件) |
| `tests/test_bulk.py` | スクリプトの実行とエラー (10 件) |

これとは別に、ローカルの模擬 Matrix サーバーで、ログインから送信・再ログイン・一括作成までを通しで確認しました。
その確認用スクリプトはリポジトリに**含まれていません**。

## 10. 既知の問題と弱点

- **実際の matrix.org での動作は、Claude 側では確認していません。**
- **入力欄をクリックしても文字を打てないという報告があり、未解決です。** 模擬サーバーでは再現しませんでした。
  暗号化されたチャンネルでは入力欄が読み取り専用になるため、それが原因の可能性がありますが、確認できていません。
- 準備完了を知らせるシグナルが無く、利用側は `open_channel_pivot()` を再試行する必要があります。
- `channel_pivot` の保存に失敗しても、利用側には伝わりません (画面に出るだけ)。
- `_retry_transient()` が再試行するのは、`raw()` のエラーと通信例外だけです。nio 経由の 5xx 応答は
  `check()` が HTTP ステータスを渡さないので、再試行されません。
- 右クリックの設定メニューは Space の権限で有効になります。チャンネル側の権限が違うと、有効でも保存に失敗します。
- 入力途中の文章がチャンネルを切り替えても残ります。また、過去ログを読んでいる間も新着が既読になることがあります。
- 複数の `ChatOpsWidget` を同時に使うと、同じセッションファイルを共有して上書きし合います。

## 11. 変更するときの手がかり

| やりたいこと | 見る場所 |
|---|---|
| 公開 API を足す | `widget.py`。`docs/AI_HANDOFF.md` の表と `FakeChatOpsWidget` も更新する |
| サーバーメニューに項目を足す | `ui/channel_view.py` でシグナルを定義し、`ChatOpsUi._wire()` でつなぐ |
| Matrix の操作を足す | `MatrixBackend` に `submit()` を使うメソッドを作り、結果はシグナルで返す |
| ログインごとの状態を足す | `MatrixBackend._reset_state()` でも初期化する |
| 一括作成の関数を足す | `chat/bulk_script.py` の `run_script()` で `exec` に渡す辞書 |
