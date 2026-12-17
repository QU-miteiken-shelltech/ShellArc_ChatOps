"""ChatOps バックエンド (Matrix 通信・データ管理)。

構成:
    config.py         定数 (接続先は matrix.org 固定)
    models.py         データ構造 (ChatMessage / Role / SpaceStructure など)
    session_store.py  ログインセッションの保存
    oauth.py          ブラウザログインとトークン更新
    matrix_backend.py nio クライアント・同期ループ・送受信 (asyncio 専用スレッド)
    space_service.py  サーバー/カテゴリー/チャンネル ⇔ Matrix Space の対応付け
    role_service.py   Discord 風ロール (独自 state) と Power Level の同期
    event_parser.py   生イベント → models 変換
    mention.py        送信 content の組み立て (メンション・返信・Markdown)
    formatting.py     Markdown 変換・受信 HTML のサニタイズ・表示用レンダラ
    timeline_store.py チャンネルごとのメッセージ保持 (UI スレッド)
    media_cache.py    画像サムネイルのキャッシュ
    send_handler.py   ChatOpSendHandler (送信後の処理)
    chat_override.py  ChatOpChatOverride (ローカル専用フェイクメッセージ)
"""
