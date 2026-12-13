# ChatOps — Discord 風 Matrix クライアント

Python 3.13 / PySide6 / **matrix-nio** で作った、Discord に似せた Matrix クライアントです。
接続先は **matrix.org 公式サーバー** 固定です (`chat/config.py` の `HOMESERVER`)。

## セットアップ

```bash
python3.13 -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python main.py
```

テスト (Qt / サーバー不要の部分):

```bash
pip install pytest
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
| カテゴリー作成 | サーバー名 ▾ → 「カテゴリーを作成」。見出しクリックで折りたたみ |
| ファイル | ⊕ ボタン / ドラッグ&ドロップで添付。画像はサムネイル表示、クリック / ⬇ で保存 |
| その他 | 未読・メンション数バッジ、既読マーカー送信、連続投稿のまとめ表示、日付区切り、送信失敗時の再送信、メッセージ削除 |

作成・ロール管理は Power Level 50 以上 (モデレーター) のときだけメニューが有効になります。

## ファイル構成

```
main.py                  起動・ログイン画面とメイン画面の切り替え
ui/
  chatops_ui.py          class ChatOpsUi(QWidget)  … 全部品を配置し、バックエンドと配線
  channel_view.py        class ChannelView         … 左のチャンネル一覧サイドバー
  channel_chip.py        class ChannelChip         … 一覧の各チャンネル (クリックで開く)
  chat_area.py           class ChatArea            … メインのチャットエリア (別名 CharArea)
  msg_widget.py          class MessageWidget       … 1 メッセージの表示ボックス
  msg_type_bar.py        class MessageTypeBar      … 入力欄
  msk_workbar.py         class MskWorkBar          … 入力欄の真下 (空・ご自身で実装)
  msk_sidebar.py         class MskSideBar          … 右サイド (空・ご自身で実装)
  dialogs.py             ログイン / チャンネル作成 / カテゴリー作成 / ロール管理
  emoji_picker.py        絵文字ピッカー
  common.py, styles.py   共通部品・Discord 風テーマ
chat/
  send_handler.py        class ChatOpSendHandler   … 送信後の処理
  chat_override.py       class ChatOpChatOverride  … ローカル専用フェイクメッセージ
  matrix_backend.py      nio クライアント・同期ループ・送受信
  space_service.py       サーバー/カテゴリー/チャンネル ⇔ Matrix Space
  role_service.py        ロール保存と Power Level 反映
  timeline_store.py      チャンネルごとのメッセージ保持
  event_parser.py, mention.py, formatting.py, media_cache.py, models.py, config.py, session_store.py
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
| 返信 / リアクション | `m.in_reply_to` / `m.reaction` | Matrix 標準 (返信フォールバック引用は仕様 v1.13 に従い付けない) |

**どの Space を使うか**: ログイン画面で ID / `#エイリアス` を指定するとそこに参加します。空欄なら
アカウントデータ `org.chatops.server` に記録された前回の Space、それも無ければ初回のみ
「○○ のサーバー」Space と「テキストチャンネル / #一般」を自動作成します (UI にサーバー作成機能はありません)。

**ロールと権限の注意**: ロールを保存すると、割り当てたユーザーの Power Level が
「所持ロールの最大値」に上書きされます (ロールを外すと 0 に戻ります)。
自分自身と、自分以上の Power Level を持つ人は変更しません。

## 拡張ポイント

### ChatOpChatOverride (ローカル専用メッセージ)

```python
ov = ui.override                       # ChatOpsUi が持っているインスタンス
ov.post_system("デプロイを開始しました", level="info")      # info/success/warning/error
m = ov.post("ビルド中…", author="CI Bot", tag="BOT")
ov.edit(m, "ビルド完了 ✅", note=None)                       # 注記を消す
ov.add_reaction(m, "🎉")
ov.post_as("@alice:matrix.org", "Alice", "本人っぽく見える表示")  # タグ・注記なし
ov.remove(m); ov.clear()               # 消去
```
サーバーには一切送信されず、アプリを閉じると消えます。

### ChatOpSendHandler (送信フック)

```python
def pre(out):                          # OutgoingMessage を書き換え / None で送信中止
    if out.text == "/hello":
        ui.override.post_system("こんにちは！ (ローカルのみ)")
        return None
    return out

def post(out, echo, ok):               # 送信完了 / 失敗後
    print("sent" if ok else "failed", out.text)

ui.send_handler.pre_send_hooks.append(pre)
ui.send_handler.post_send_hooks.append(post)
```

### MskWorkBar / MskSideBar
`ui/msk_workbar.py` と `ui/msk_sidebar.py` は空の `QWidget` です。`ChatOpsUi` から
`self.work_bar` / `self.side_bar` として参照できます。サイドバーの幅はご自身のウィジェット次第です。

## トラブルシューティング

**`CERTIFICATE_VERIFY_FAILED: unable to get local issuer certificate`**
Python が CA 証明書を見つけられていません。`pip install -r requirements.txt` で `certifi` を
入れれば解消します (`chat/tls.py` が OS 標準 + certifi の CA を読み込みます)。
macOS の python.org 版なら「/Applications/Python 3.13/Install Certificates.command」の実行でも直ります。
社内プロキシ等で独自 CA が必要な場合は、環境変数 `CHATOPS_CA_FILE` にその CA ファイルのパスを指定してください。

## 制限事項

- **E2EE (暗号化) 非対応**: matrix-nio の暗号化には libolm が必要なため。暗号化ルームのメッセージは
  「🔒 暗号化されたメッセージ」と表示され、そのルームへの送信はブロックします (平文漏れ防止)。
  作成するチャンネルは非暗号化です。
- ログインはパスワード (MAS の互換レイヤー経由) またはアクセストークン。ブラウザでの OIDC ログインは未実装。
- アクセストークンは `~/.config/chatops/session.json` に平文保存されます (権限 600)。
- アバター画像は読み込まず、色付きイニシャルで表示します。
- メッセージの編集は「受信して (編集済み) 表示」のみで、送信側の編集機能はありません。
- 同期が長時間途切れた場合の履歴の隙間 (limited timeline) は埋めません。
- スポイラーは背景と同色で表示し、テキスト選択で読めます (クリックでの表示切替は無し)。
