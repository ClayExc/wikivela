"""企业微信官方回调加解密协议（WXBizMsgCrypt: SHA1 验签 + AES-256-CBC + XML）。

严格对齐企业微信官方文档：
- EncodingAESKey 为 43 字符 Base64 串，补 '=' 后解码得 32 字节 AES Key，IV 为 Key 前 16 字节；
- 明文结构：16 字节随机串 + 4 字节网络字节序长度 + UTF-8 消息体 + ReceiveID(CorpID) + PKCS#7(32 字节块) 填充；
- 签名：`sha1("".join(sorted([token, timestamp, nonce, encrypt])))`；
- 同时支持 `GET` URL 回调验证解密 `echostr` 与 `POST` XML 消息解密与加密回复。
"""

from __future__ import annotations

import base64
import hashlib
import os
import struct
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from backend.core.exceptions import AppError, ValidationError


def _pkcs7_pad_32(data: bytes) -> bytes:
    block = 32
    pad_len = block - (len(data) % block)
    return data + bytes([pad_len] * pad_len)


def _pkcs7_unpad_32(data: bytes) -> bytes:
    if not data:
        raise ValueError("空密文块")
    pad_len = data[-1]
    if pad_len < 1 or pad_len > 32 or pad_len > len(data):
        raise ValueError("PKCS#7 填充长度异常")
    if data[-pad_len:] != bytes([pad_len] * pad_len):
        raise ValueError("PKCS#7 填充校验失败")
    return data[:-pad_len]


def _decode_aes_key(encoding_aes_key: str) -> bytes:
    clean = encoding_aes_key.strip()
    if len(clean) != 43:
        raise ValidationError("企业微信 EncodingAESKey 必须为 43 位字符")
    key = base64.b64decode(clean + "=")
    if len(key) != 32:
        raise ValidationError("企业微信 AES 密钥长度必须为 32 字节")
    return key


def wecom_signature(token: str, timestamp: str, nonce: str, encrypt: str) -> str:
    items = sorted([token, timestamp, nonce, encrypt])
    return hashlib.sha1("".join(items).encode("utf-8")).hexdigest()


def wecom_encrypt(
    *, token: str, encoding_aes_key: str, receive_id: str, plaintext: str
) -> tuple[str, str, str, str]:
    """按 WXBizMsgCrypt 加密明文并返回 `(encrypt_b64, signature, timestamp, nonce)`。"""
    key = _decode_aes_key(encoding_aes_key)
    iv = key[:16]
    msg_bytes = plaintext.encode("utf-8")
    rid_bytes = receive_id.encode("utf-8")
    raw = os.urandom(16) + struct.pack("!I", len(msg_bytes)) + msg_bytes + rid_bytes
    padded = _pkcs7_pad_32(raw)
    cipher = Cipher(algorithms.AES(key), modes.CBC(iv))
    enc = cipher.encryptor()
    ciphertext = enc.update(padded) + enc.finalize()
    encrypt_b64 = base64.b64encode(ciphertext).decode("ascii")
    ts = str(int(time.time()))
    nonce = os.urandom(6).hex()
    sig = wecom_signature(token, ts, nonce, encrypt_b64)
    return encrypt_b64, sig, ts, nonce


def wecom_decrypt(
    *,
    token: str,
    encoding_aes_key: str,
    receive_id: str,
    msg_signature: str,
    timestamp: str,
    nonce: str,
    encrypt_b64: str,
) -> str:
    """校验 SHA1 签名并按 WXBizMsgCrypt 解密，返回 UTF-8 明文。"""
    expected = wecom_signature(token, timestamp, nonce, encrypt_b64)
    if expected != msg_signature.strip().lower():
        raise AppError("企业微信回调签名校验失败", code="WECOM_INVALID_SIGNATURE", status_code=401)
    try:
        key = _decode_aes_key(encoding_aes_key)
        iv = key[:16]
        ciphertext = base64.b64decode(encrypt_b64)
        cipher = Cipher(algorithms.AES(key), modes.CBC(iv))
        dec = cipher.decryptor()
        padded = dec.update(ciphertext) + dec.finalize()
        unpadded = _pkcs7_unpad_32(padded)
        msg_len = struct.unpack("!I", unpadded[16:20])[0]
        msg = unpadded[20 : 20 + msg_len].decode("utf-8")
        actual_rid = unpadded[20 + msg_len :].decode("utf-8")
    except AppError:
        raise
    except Exception as exc:
        raise AppError(f"企业微信报文解密失败：{exc}", code="WECOM_DECRYPT_FAILED", status_code=400) from exc

    if receive_id and actual_rid != receive_id:
        raise AppError("企业微信 ReceiveID/CorpID 不匹配", code="WECOM_CORPID_MISMATCH", status_code=401)
    return msg


@dataclass
class WeComIncomingMessage:
    from_user: str
    to_user: str
    msg_id: str
    msg_type: str
    content: str


def parse_wecom_encrypted_xml(
    *,
    token: str,
    encoding_aes_key: str,
    receive_id: str,
    msg_signature: str,
    timestamp: str,
    nonce: str,
    raw_xml: bytes,
) -> WeComIncomingMessage:
    """解析企业微信加密 XML 请求体并提取消息字段。"""
    try:
        outer = ET.fromstring(raw_xml)
        enc_node = outer.find("Encrypt")
        if enc_node is None or not (enc_node.text or "").strip():
            raise ValidationError("企业微信 XML 缺少 Encrypt 节点")
    except ET.ParseError as exc:
        raise ValidationError(f"企业微信 XML 格式无效：{exc}") from exc

    inner_xml = wecom_decrypt(
        token=token,
        encoding_aes_key=encoding_aes_key,
        receive_id=receive_id,
        msg_signature=msg_signature,
        timestamp=timestamp,
        nonce=nonce,
        encrypt_b64=enc_node.text.strip(),
    )
    inner = ET.fromstring(inner_xml.encode("utf-8"))
    return WeComIncomingMessage(
        from_user=(inner.findtext("FromUserName") or "").strip(),
        to_user=(inner.findtext("ToUserName") or "").strip(),
        msg_id=(inner.findtext("MsgId") or "").strip(),
        msg_type=(inner.findtext("MsgType") or "text").strip(),
        content=(inner.findtext("Content") or "").strip(),
    )


def build_wecom_encrypted_reply_xml(
    *,
    token: str,
    encoding_aes_key: str,
    receive_id: str,
    to_user: str,
    from_user: str,
    reply_text: str,
) -> str:
    """构造企业微信被动加密回复 XML（使用 CDATA 转义防注入）。"""
    safe_text = reply_text.replace("]]>", "]]]]><![CDATA[>")
    now_ts = int(time.time())
    inner_xml = (
        f"<xml>"
        f"<ToUserName><![CDATA[{to_user}]]></ToUserName>"
        f"<FromUserName><![CDATA[{from_user}]]></FromUserName>"
        f"<CreateTime>{now_ts}</CreateTime>"
        f"<MsgType><![CDATA[text]]></MsgType>"
        f"<Content><![CDATA[{safe_text}]]></Content>"
        f"</xml>"
    )
    enc_b64, sig, ts, nonce = wecom_encrypt(
        token=token,
        encoding_aes_key=encoding_aes_key,
        receive_id=receive_id,
        plaintext=inner_xml,
    )
    return (
        f"<xml>"
        f"<Encrypt><![CDATA[{enc_b64}]]></Encrypt>"
        f"<MsgSignature><![CDATA[{sig}]]></MsgSignature>"
        f"<TimeStamp>{ts}</TimeStamp>"
        f"<Nonce><![CDATA[{nonce}]]></Nonce>"
        f"</xml>"
    )
