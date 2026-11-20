"""本地账号接口（P7/G6 预留）。

接口合同：
- :class:`AccountStore`：管理员/成员双角色、安全口令哈希（Argon2id）、
  最小授权校验；
- 日志与配置中禁止出现明文口令或哈希值本身。

实现属 P7；在此之前所有数据访问不受账号限制（本地单人科研模式），
登录界面不出现。
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from enum import Enum

from echomeet.core.errors import EchoMeetError


class AccountError(EchoMeetError):
    """账号/口令/授权操作非法。"""


class Role(str, Enum):
    ADMIN = "admin"
    MEMBER = "member"


@dataclass(frozen=True)
class Account:
    """账号信息（不含口令材料本体）。"""

    username: str
    role: Role
    created_utc: str


class AccountStore(ABC):
    """账号存储与校验接口（P7 实现）。"""

    @abstractmethod
    def initialize_admin(self, username: str, password: str) -> Account:
        """首次设置管理员（默认初次启动流程）。password 只在调用栈内使用。"""

    @abstractmethod
    def verify(self, username: str, password: str) -> Account | None:
        """校验口令；失败返回 None（不抛异常，防时序侧信道外泄用户存在性）。"""

    @abstractmethod
    def has_admin(self) -> bool:
        """是否已初始化管理员。"""


class StubAccountStore(AccountStore):
    """占位实现：显式拒绝（P7 前为无账号单人模式）。"""

    def initialize_admin(self, username: str, password: str) -> Account:  # pragma: no cover
        raise AccountError("账号体系尚未实现（P7/G6）。")

    def verify(self, username: str, password: str) -> Account | None:  # pragma: no cover
        raise AccountError("账号体系尚未实现（P7/G6）。")

    def has_admin(self) -> bool:  # pragma: no cover
        return False
