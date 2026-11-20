"""凭据加密：db_url 等敏感 DSN 落库前加密（Fernet，密钥由 PLATFORM_SECRET_KEY 派生）。

兼容历史明文：解密时没有 enc: 前缀原样返回，可平滑迁移。
"""
from __future__ import annotations

import base64
import hashlib
import os
import re

PREFIX = "enc:v1:"


def _fernet():
    from cryptography.fernet import Fernet
    raw = os.environ.get("PLATFORM_SECRET_KEY", "")
    if not raw:
        from django.conf import settings
        raw = settings.SECRET_KEY
    key = base64.urlsafe_b64encode(hashlib.sha256(raw.encode("utf-8")).digest())
    return Fernet(key)


def encrypt(value: str) -> str:
    if not value or str(value).startswith(PREFIX):
        return value
    return PREFIX + _fernet().encrypt(str(value).encode("utf-8")).decode("ascii")


def decrypt(value: str) -> str:
    if not value or not str(value).startswith(PREFIX):
        return value
    try:
        return _fernet().decrypt(str(value)[len(PREFIX):].encode("ascii")).decode("utf-8")
    except Exception:
        return ""  # 密钥变了：明确失效，不返回密文当 DSN 用


def mask(value: str) -> str:
    """展示用脱敏：保留协议与主机，隐藏账号密码。"""
    text = str(value or "")
    if not text:
        return ""
    if text.startswith(PREFIX):
        text = decrypt(text)
    m = re.match(r"^([a-zA-Z+]+://)([^@/]*@)?([^/]*)(/.*)?$", text)
    if not m:
        return "••••"
    return f"{m.group(1)}{'***@' if m.group(2) else ''}{m.group(3)}"
