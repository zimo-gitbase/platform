"""Entry validation shared by both discovery workflows."""
import ipaddress
from urllib.parse import urlsplit

from apps.projects.security_scan import host_allowed


def entry_error(project, url):
    if not url:
        return ""
    try:
        parts = urlsplit(url)
        if (parts.scheme not in ("http","https") or parts.username is not None or parts.password is not None
                or parts.query or parts.fragment or "\\" in url or any(c.isspace() for c in url)
                or not host_allowed(project,url)):
            return "请填写授权范围内的 HTTP 或 HTTPS 入口，去除凭据、查询参数和片段"
        _ = parts.port
        # A private IP alone is not authorization to inspect another host on the LAN.
        host = (parts.hostname or "").lower()
        try:
            loopback = ipaddress.ip_address(host).is_loopback
        except ValueError:
            loopback = host == "localhost"
        if not loopback and host not in {str(h).lower() for h in (project.allowed_hosts or [])}:
            return "运行采集只允许本机入口或项目明确授权的主机，请先核实测试目标"
    except ValueError:
        return "运行地址无效"
    return ""
