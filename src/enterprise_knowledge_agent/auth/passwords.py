"""Argon2id 密码哈希。

只使用 pwdlib 的推荐配置（Argon2id），不自行实现密码算法。
"""

from functools import lru_cache

from pwdlib import PasswordHash
from pwdlib.exceptions import PwdlibError

PASSWORD_MIN_LENGTH = 12
PASSWORD_MAX_LENGTH = 128


@lru_cache
def _hasher() -> PasswordHash:
    return PasswordHash.recommended()


@lru_cache
def _dummy_hash() -> str:
    """惰性生成的 dummy hash，仅用于降低用户名枚举的时间侧信道。"""
    return _hasher().hash("dummy-password-never-used-for-authentication")


def hash_password(password: str) -> str:
    _validate_password_length(password)
    return _hasher().hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    if not password or not password_hash:
        return False
    try:
        return _hasher().verify(password, password_hash)
    except (PwdlibError, ValueError, TypeError):
        return False


def verify_dummy_password(password: str) -> None:
    """用户不存在时也执行一次真实 Argon2 校验，随后统一返回登录失败。"""
    verify_password(password or "invalid", _dummy_hash())


def _validate_password_length(password: str) -> None:
    if len(password) < PASSWORD_MIN_LENGTH:
        raise ValueError(f"密码长度不能少于 {PASSWORD_MIN_LENGTH} 位")
    if len(password) > PASSWORD_MAX_LENGTH:
        raise ValueError(f"密码长度不能超过 {PASSWORD_MAX_LENGTH} 位")
