"""兼容层：Store 已拆分到 demo/store/，这里只做 re-export。

保留该模块是为了让既有 import（dashboard、tests、skills）无需改动：
    from demo.sqlite_store import Store, DEFAULT_DB, connect, ...
新代码建议直接 `from demo.store import ...`。
"""
from __future__ import annotations

if __package__:
    from .contracts import canonical_json, now_iso, sha256_hex
    from .store import (
        DEFAULT_DB,
        MIGRATIONS,
        ROOT,
        SCHEMA,
        SCHEMA_VERSION,
        Store,
        connect,
        initialize,
        insert_message,
        new_id,
        transaction,
    )
else:  # Support `python demo/dashboard_server.py` as well as `python -m demo.dashboard_server`.
    from contracts import canonical_json, now_iso, sha256_hex
    from store import (
        DEFAULT_DB,
        MIGRATIONS,
        ROOT,
        SCHEMA,
        SCHEMA_VERSION,
        Store,
        connect,
        initialize,
        insert_message,
        new_id,
        transaction,
    )

__all__ = [
    "Store", "DEFAULT_DB", "SCHEMA", "SCHEMA_VERSION", "MIGRATIONS", "ROOT",
    "connect", "initialize", "transaction", "new_id", "insert_message",
    "now_iso", "canonical_json", "sha256_hex",
]


if __name__ == "__main__":
    print(initialize())
