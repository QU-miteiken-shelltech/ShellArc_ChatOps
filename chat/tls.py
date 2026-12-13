"""HTTPS 接続用の SSL コンテキスト。

macOS の python.org 版 Python などは OS の証明書ストアを参照しないため、
"CERTIFICATE_VERIFY_FAILED: unable to get local issuer certificate" で接続に失敗します。
そこで「OS 標準の CA」に加えて certifi (Mozilla の CA バンドル) も読み込みます。
証明書の検証自体は常に有効のままです (無効化はしません)。

環境変数 SSL_CERT_FILE を設定している場合 (社内プロキシ等) はそれも反映されます。
"""

from __future__ import annotations

import os
import ssl

_ctx: ssl.SSLContext | None = None


def ssl_context() -> ssl.SSLContext:
    global _ctx
    if _ctx is not None:
        return _ctx
    ctx = ssl.create_default_context()          # OS 標準 + SSL_CERT_FILE / SSL_CERT_DIR
    try:
        import certifi
        ctx.load_verify_locations(cafile=certifi.where())
    except ImportError:
        print("[ChatOps] certifi が見つかりません。証明書エラーが出る場合は "
              "`pip install certifi` を実行してください。")
    extra = os.environ.get("CHATOPS_CA_FILE")   # 追加の CA ファイル (任意)
    if extra:
        ctx.load_verify_locations(cafile=extra)
    _ctx = ctx
    return ctx
