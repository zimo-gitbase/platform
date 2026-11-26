import base64
import hashlib
import hmac
import json
import logging
import os
import time
import urllib.parse
import urllib.request
from typing import Any

from django.conf import settings
from django.core.mail import send_mail

logger = logging.getLogger(__name__)


def _post_json(url: str, payload: dict[str, Any], timeout: int = 8) -> dict[str, Any]:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        headers={"Content-Type": "application/json; charset=utf-8"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        body = resp.read().decode("utf-8", errors="replace")
        try:
            return json.loads(body)
        except Exception:
            return {"raw": body, "status": resp.status}


def send_feishu(webhook_url: str, title: str, content: str, secret: str = "") -> dict[str, Any]:
    payload: dict[str, Any] = {
        "msg_type": "interactive",
        "card": {
            "header": {"title": {"tag": "plain_text", "content": title}},
            "elements": [{"tag": "markdown", "content": content}],
        },
    }
    if secret:
        ts = str(int(time.time()))
        string_to_sign = f"{ts}\n{secret}"
        hmac_code = hmac.new(string_to_sign.encode("utf-8"), digestmod=hashlib.sha256).digest()
        payload["timestamp"] = ts
        payload["sign"] = base64.b64encode(hmac_code).decode("utf-8")
    return _post_json(webhook_url, payload)


def send_dingtalk(webhook_url: str, title: str, content: str, secret: str = "") -> dict[str, Any]:
    target_url = webhook_url
    if secret:
        ts = str(int(round(time.time() * 1000)))
        string_to_sign = f"{ts}\n{secret}"
        hmac_code = hmac.new(secret.encode("utf-8"), string_to_sign.encode("utf-8"), digestmod=hashlib.sha256).digest()
        sign = urllib.parse.quote_plus(base64.b64encode(hmac_code))
        sep = "&" if "?" in target_url else "?"
        target_url = f"{target_url}{sep}timestamp={ts}&sign={sign}"
    payload = {"msgtype": "markdown", "markdown": {"title": title, "text": f"### {title}\n{content}"}}
    return _post_json(target_url, payload)


def send_wecom(webhook_url: str, title: str, content: str) -> dict[str, Any]:
    payload = {"msgtype": "markdown", "markdown": {"content": f"### {title}\n{content}"}}
    return _post_json(webhook_url, payload)


def send_email_alert(recipients: list[str], title: str, content: str) -> dict[str, Any]:
    if not recipients:
        return {"ok": False, "error": "未提供收件人邮箱"}
    from_email = getattr(settings, "DEFAULT_FROM_EMAIL", None) or os.environ.get("DEFAULT_FROM_EMAIL", "noreply@platform.local")
    sent = send_mail(subject=title, message=content, from_email=from_email, recipient_list=recipients, fail_silently=False)
    return {"ok": sent > 0, "sent": sent}


def send_alert(
    channel: str,
    title: str,
    content: str,
    webhook_url: str = "",
    secret: str = "",
    recipients: list[str] | None = None,
) -> dict[str, Any]:
    """
    统一告警发送入口：支持 feishu / dingtalk / wecom / email。
    """
    channel = (channel or "").strip().lower()
    try:
        if channel == "feishu":
            url = webhook_url or os.environ.get("FEISHU_WEBHOOK_URL", "")
            if not url:
                return {"ok": False, "channel": channel, "error": "未配置飞书 Webhook"}
            return {"ok": True, "channel": channel, "resp": send_feishu(url, title, content, secret)}
        if channel == "dingtalk":
            url = webhook_url or os.environ.get("DINGTALK_WEBHOOK_URL", "")
            if not url:
                return {"ok": False, "channel": channel, "error": "未配置钉钉 Webhook"}
            return {"ok": True, "channel": channel, "resp": send_dingtalk(url, title, content, secret)}
        if channel == "wecom":
            url = webhook_url or os.environ.get("WECOM_WEBHOOK_URL", "")
            if not url:
                return {"ok": False, "channel": channel, "error": "未配置企业微信 Webhook"}
            return {"ok": True, "channel": channel, "resp": send_wecom(url, title, content)}
        if channel == "email":
            return {"channel": channel, **send_email_alert(recipients or [], title, content)}
        return {"ok": False, "channel": channel, "error": f"不支持的告警渠道: {channel}"}
    except Exception as exc:
        logger.warning("发送告警失败 (%s): %s", channel, exc)
        return {"ok": False, "channel": channel, "error": str(exc)}
