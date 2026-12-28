"""Entry validation shared by both discovery workflows."""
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
    except ValueError:
        return "运行地址无效"
    return ""
