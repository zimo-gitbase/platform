"""安全基础扫描（授权白名单内、非破坏性）：仅检查响应安全头与信息泄露，不发送攻击载荷。

白名单规则：目标 host 必须命中 项目.allowed_hosts，或属于本机/内网地址（localhost、127.0.0.1、192.168.*、10.*）。
"""
from __future__ import annotations
import ipaddress
from urllib.parse import urlparse
import requests

SECURITY_HEADERS = {
    "content-security-policy": ("缺少 Content-Security-Policy", "medium"),
    "x-frame-options": ("缺少 X-Frame-Options，存在点击劫持风险", "medium"),
    "strict-transport-security": ("缺少 Strict-Transport-Security（HTTPS 站点）", "low"),
    "x-content-type-options": ("缺少 X-Content-Type-Options: nosniff", "low"),
    "referrer-policy": ("缺少 Referrer-Policy", "low"),
}

def host_allowed(project, url: str) -> bool:
    host = (urlparse(url).hostname or "").lower()
    if not host:
        return False
    if host in [h.lower() for h in (project.allowed_hosts or [])]:
        return True
    if host in ("localhost", "host.docker.internal"):
        # host.docker.internal 是 Docker 容器访问宿主机的标准别名，与 localhost 同属本机范围
        return True
    try:
        ip = ipaddress.ip_address(host)
        # 私有/回环可用；但链路本地（含云元数据 169.254.169.254 / fe80::）一律拒绝
        if ip.is_link_local:
            return False
        return ip.is_private or ip.is_loopback
    except ValueError:
        return False

def scan(project, base_url: str) -> dict:
    if not host_allowed(project, base_url):
        return {"allowed": False, "findings": [],
                "error": "目标不在授权白名单内：请先在项目 allowed_hosts 中加入该域名，或使用本机/内网测试地址"}
    findings = []
    try:
        resp = requests.get(base_url, timeout=10, allow_redirects=False)
        headers = {k.lower(): v for k, v in resp.headers.items()}
        is_https = base_url.lower().startswith("https://")
        for header, (msg, severity) in SECURITY_HEADERS.items():
            if header == "strict-transport-security" and not is_https:
                continue
            if header not in headers:
                findings.append({"check": header, "severity": severity, "message": msg})
        if "server" in headers and any(ch.isdigit() for ch in headers["server"]):
            findings.append({"check": "server", "severity": "low",
                             "message": f"Server 头暴露版本信息：{headers['server']}"})
        if "x-powered-by" in headers:
            findings.append({"check": "x-powered-by", "severity": "low",
                             "message": f"X-Powered-By 暴露技术栈：{headers['x-powered-by']}"})
        return {"allowed": True, "status_code": resp.status_code, "findings": findings, "error": ""}
    except requests.RequestException as exc:
        return {"allowed": True, "findings": [], "error": f"目标不可达：{exc}"}
