"""密码哈希与服务端会话令牌工具。

使用标准库 PBKDF2-HMAC-SHA256 与随机盐值保护密码，使用 SHA-256 哈希保存
会话令牌，避免明文凭据落盘，且零原生编译依赖。
"""

from __future__ import annotations

import hashlib
import hmac
import secrets


_PBKDF2_ITERATIONS = 120_000


def hash_password(password: str, *, salt_hex: str | None = None) -> str:
    """生成带独立随机盐的密码哈希串。"""

    salt = bytes.fromhex(salt_hex) if salt_hex else secrets.token_bytes(16)
    derived = hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-8"),
        salt,
        _PBKDF2_ITERATIONS,
    )
    return f"pbkdf2_sha256${_PBKDF2_ITERATIONS}${salt.hex()}${derived.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    """使用常量时间比对校验密码。"""

    try:
        algorithm, iterations_str, salt_hex, expected_hex = stored_hash.split("$")
        if algorithm != "pbkdf2_sha256":
            return False
        iterations = int(iterations_str)
        salt = bytes.fromhex(salt_hex)
    except ValueError:
        return False

    derived = hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-8"),
        salt,
        iterations,
    )
    return hmac.compare_digest(derived.hex(), expected_hex)


def generate_session_token() -> str:
    """生成高熵随机访问令牌。"""

    return f"wv_{secrets.token_urlsafe(32)}"


def hash_token(token: str, secret: str) -> str:
    """对会话令牌做 HMAC-SHA256 摘要，数据库仅保存摘要。"""

    return hmac.new(
        secret.encode("utf-8"),
        token.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
