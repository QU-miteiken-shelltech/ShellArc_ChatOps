"""アプリ全体の定数設定。

接続先は要件どおり Matrix.org 公式サーバーに固定しています。
(matrix.org のクライアント API の実体は matrix-client.matrix.org です)
"""

from __future__ import annotations

import os
from pathlib import Path

APP_NAME = "ChatOps"
DEVICE_NAME = "ChatOps (PySide6)"
# ブラウザログインの承認画面に出るリンク先 (認証サーバーへの登録に必須)
CLIENT_URI = "https://github.com/QU-miteiken-shelltech/ShellArc_ChatOps"

# ---- 接続先 ----------------------------------------------------------------
HOMESERVER = "https://matrix-client.matrix.org"
SERVER_NAME = "matrix.org"

# ---- 保存先 ----------------------------------------------------------------
# 環境変数 CHATOPS_CONFIG_DIR で変更可能
CONFIG_DIR = Path(os.environ.get("CHATOPS_CONFIG_DIR", Path.home() / ".config" / "chatops"))
SESSION_FILE = CONFIG_DIR / "session.json"

# ---- 独自イベント ------------------------------------------------------------
# Matrix には Discord の「ロール」が無いため、Space ルームの state として保存する
ROLES_EVENT_TYPE = "org.chatops.roles"
# チャンネルごとの channel_pivot を保存する state (content: {"channel_pivot": "..."})
CHANNEL_PIVOT_EVENT_TYPE = "org.chatops.channel_pivot"
# メッセージ content 内に「どのロールをメンションしたか」を入れるキー
ROLE_MENTIONS_KEY = "org.chatops.role_mentions"

# ---- 同期・履歴 --------------------------------------------------------------
SYNC_TIMEOUT_MS = 30_000
SYNC_TIMELINE_LIMIT = 30
HISTORY_PAGE_SIZE = 50

# ---- 表示 -------------------------------------------------------------------
# 同じ送信者の連続メッセージをまとめて表示する時間幅 (Discord と同じ 7 分)
GROUP_WINDOW_MS = 7 * 60 * 1000

# Power Level の目安 (Matrix 標準)
POWER_DEFAULT = 0
POWER_MODERATOR = 50
POWER_ADMIN = 100
