"""本地账号层。

- P1：接口预留（store.py：AccountStore / Role / Account + 显式拒绝的占位实现）。
- P7/G6：管理员/成员双角色、Argon2id、最小授权实现 —— 尚未实现。

禁止在日志/配置中存储明文口令。
"""

from echomeet.accounts.store import (
    Account,
    AccountError,
    AccountStore,
    Role,
    StubAccountStore,
)

__all__ = ["Account", "AccountError", "AccountStore", "Role", "StubAccountStore"]