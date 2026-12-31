"""飞书事件订阅 2.0 官方加解密与协议处理（AES-256-CBC + url_verification + im.message.receive_v1）。

严格对齐飞书开放平台事件订阅 2.0 规范：
- AES Key = `SHA256(encrypt_key)`（32 字节）；
- 密文 = `base64(IV[16B] + AES-256-CBC(PKCS#7(16B, json_utf8)))`；
- 校验 `header.token` / `token` 与 `verification_token`；
- 支持 `url_verification` 握手立即返回 `{"challenge": "..."}`；
- 支持解析 `im.message.receive_v1` 消息文本并构造标准卡片/文本响应载荷。
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
from dataclasses import dataclass
from typing import Any

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from backend.core.exceptions import AppError, ValidationError


def _pkcs7_pad_16(data: bytes) -> bytes:
    pad = 16 - (len(data) % 16)
    return data + bytes([pad] * pad)


def _pkcs7_unpad_16(data: bytes) -> bytes:
    if not data:
        raise ValueError("空明文")
    pad = data[-1]
    if pad < 1 or pad > 16 or pad > len(data):
        raise ValueError("PKCS#7 填充长度异常")
    if data[-pad:] != bytes([pad] * pad):
        raise ValueError("PKCS#7 填充校验失败")
    return data[:-pad]


def feishu_encrypt_event(encrypt_key: str, payload: dict[str, Any]) -> dict[str, str]:
    """按飞书事件订阅 2.0 规范加密事件 JSON（用于本地协议自检与测试）。"""
    key = hashlib.sha256(encrypt_key.encode("utf-8")).digest()
    iv = os.urandom(16)
    raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    cipher = Cipher(algorithms.AES(key), modes.CBC(iv))
    enc = cipher.encryptor()
    ct = enc.update(_pkcs7_pad_16(raw)) + enc.finalize()
    return {"encrypt": base64.b64encode(iv + ct).decode("ascii")}


def feishu_decrypt_event(encrypt_key: str, encrypt_b64: str) -> dict[str, Any]:
    """解密飞书加密事件 `{"encrypt": "..."}`。"""
    if not encrypt_key:
        raise AppError("未配置飞书 Encrypt Key，无法解密加密事件", code="FEISHU_NO_KEY", status_code=401)
    try:
        key = hashlib.sha256(encrypt_key.encode("utf-8")).digest()
        raw = base64.b64decode(encrypt_b64)
        iv, ct = raw[:16], raw[16:]
        cipher = Cipher(algorithms.AES(key), modes.CBC(iv))
        dec = cipher.decryptor()
        plain = _pkcs7_unpad_16(dec.update(ct) + dec.finalize())
        parsed = json.loads(plain.decode("utf-8"))
        if not isinstance(parsed, dict):
            raise ValueError("解密结果不是 JSON 对象")
        return parsed
    except AppError:
        raise
    except Exception as exc:
        raise AppError(f"飞书事件解密失败：{exc}", code="FEISHU_DECRYPT_FAILED", status_code=400) from exc


@dataclass
class FeishuParsedEvent:
    kind: str  # "url_verification" | "message" | "ignored"
    challenge: str = ""
    event_id: str = ""
    chat_id: str = ""
    sender_open_id: str = ""
    text: str = ""


def parse_feishu_event_v2(
    body: dict[str, Any],
    *,
    encrypt_key: str = "",
    verification_token: str = "",
) -> FeishuParsedEvent:
    """解析飞书事件订阅 2.0 报文（自动处理加密与明文模式）。"""
    payload = body
    if "encrypt" in body and isinstance(body["encrypt"], str):
        payload = feishu_decrypt_event(encrypt_key, body["encrypt"])

    # 校验 verification_token（若服务端已配置）
    if verification_token:
        header = payload.get("header") if isinstance(payload.get("header"), dict) else {}
        got_token = str(header.get("token") or payload.get("token") or "")
        if got_token != verification_token:
            raise AppError("飞书 Verification Token 校验失败", code="FEISHU_INVALID_TOKEN", status_code=401)

    if payload.get("type") == "url_verification":
        challenge = str(payload.get("challenge") or "")
        if not challenge:
            raise ValidationError("飞书 url_verification 缺少 challenge")
        return FeishuParsedEvent(kind="url_verification", challenge=challenge)

    header = payload.get("header") if isinstance(payload.get("header"), dict) else {}
    event_type = str(header.get("event_type") or "")
    event_id = str(header.get("event_id") or "")
    if event_type != "im.message.receive_v1":
        return FeishuParsedEvent(kind="ignored", event_id=event_id)

    event = payload.get("event") if isinstance(payload.get("event"), dict) else {}
    message = event.get("message") if isinstance(event.get("message"), dict) else {}
    sender = event.get("sender") if isinstance(event.get("sender"), dict) else {}
    sender_id = sender.get("sender_id") if isinstance(sender.get("sender_id"), dict) else {}

    raw_content = str(message.get("content") or "{}")
    try:
        content_obj = json.loads(raw_content)
        text = str(content_obj.get("text") or "").strip() if isinstance(content_obj, dict) else raw_content.strip()
    except Exception:
        text = raw_content.strip()

    return FeishuParsedEvent(
        kind="message",
        event_id=event_id,
        chat_id=str(message.get("chat_id") or ""),
        sender_open_id=str(sender_id.get("open_id") or ""),
        text=text,
    )
