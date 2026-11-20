"""Jira REST API v3 客户端（纯 requests，不引入第三方 SDK）。

只覆盖缺陷同步需要的动作：建单、JQL 搜索、读状态、状态映射。
配置全部来自环境变量（见 docs/jira-sync.md）：

    JIRA_URL           https://your.atlassian.net
    JIRA_EMAIL         登录邮箱（Basic Auth 用户名）
    JIRA_API_TOKEN     API Token（不是登录密码）
    JIRA_PROJECT_KEY   Jira 项目 Key，如 PLAT

可选：JIRA_ISSUE_TYPE（默认 Bug）、JIRA_TIMEOUT（默认 20 秒）、
JIRA_VERIFY_SSL（"0" 关闭证书校验，自签内网实例用）。

设计取舍：
- 不隐式重试：建单失败必须把错误汇总给调用方，由人决定是否重跑，
  自动重试会在超时但实际成功时造出重复单。
- 不吞异常：网络/HTTP/响应结构问题统一抛 JiraError，命令层逐条记录、不中断。
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field

import requests

DEFAULT_ISSUE_TYPE = "Bug"
DEFAULT_TIMEOUT = 20

# Jira 状态名 → 本地缺陷状态（项目实际状态名可在 Jira 后台改名，
# 所以按小写归一后查表，并保留前缀兜底的启发式规则）。
STATUS_MAP = {
    # 待处理
    "to do": "new",
    "todo": "new",
    "open": "new",
    "backlog": "new",
    "new": "new",
    "待办": "new",
    "未开始": "new",
    # 处理中
    "in progress": "fixing",
    "in development": "fixing",
    "in review": "fixing",
    "in review / qa": "fixing",
    "review": "fixing",
    "进行中": "fixing",
    "修复中": "fixing",
    "开发中": "fixing",
    # 已完成（Done 分类）
    "done": "fixed",
    "resolved": "fixed",
    "fixed": "fixed",
    "完成": "fixed",
    "已解决": "fixed",
    "已验证": "verified",
    "verified": "verified",
    "已关闭": "closed",
    "closed": "closed",
    "cancelled": "closed",
    "canceled": "closed",
    "won't do": "closed",
    "reopened": "reopened",
    "重新打开": "reopened",
}

# 前缀兜底：Jira 上常见「In Progress (Dev)」「Done (Deployed)」这类带后缀的状态名。
_PREFIX_RULES = (
    ("to do", "new"),
    ("todo", "new"),
    ("open", "new"),
    ("backlog", "new"),
    ("in progress", "fixing"),
    ("in development", "fixing"),
    ("in review", "fixing"),
    ("done", "fixed"),
    ("resolved", "fixed"),
    ("verified", "verified"),
    ("closed", "closed"),
    ("cancelled", "closed"),
    ("canceled", "closed"),
    ("reopen", "reopened"),
)


class JiraError(Exception):
    """Jira 调用失败（网络、HTTP 状态码、响应结构不符合预期）。"""


class JiraConfigError(Exception):
    """Jira 配置缺失或不合法；命令层会转成 CommandError。"""


def map_status(jira_status: str) -> str | None:
    """Jira 状态名 → 本地 Defect.status；无法识别返回 None（不猜）。"""
    name = (jira_status or "").strip().lower()
    if not name:
        return None
    if name in STATUS_MAP:
        return STATUS_MAP[name]
    for prefix, local in _PREFIX_RULES:
        if name.startswith(prefix):
            return local
    return None


def adf_doc(text: str) -> dict:
    """纯文本 → Atlassian Document Format。

    Jira Cloud 的 /rest/api/3 不接受 description 为裸字符串（会 400），
    必须给 ADF。空行不生成段落，避免空节点导致 400。
    """
    paragraphs = []
    for line in (text or "").splitlines():
        line = line.strip()
        if not line:
            continue
        paragraphs.append({"type": "paragraph",
                           "content": [{"type": "text", "text": line[:2000]}]})
    if not paragraphs:  # Jira 拒绝空 content
        paragraphs = [{"type": "paragraph", "content": [{"type": "text", "text": "-"}]}]
    return {"type": "doc", "version": 1, "content": paragraphs}


@dataclass
class JiraConfig:
    url: str
    email: str
    api_token: str = field(repr=False)
    project_key: str
    issue_type: str = DEFAULT_ISSUE_TYPE
    timeout: int = DEFAULT_TIMEOUT
    verify_ssl: bool = True

    REQUIRED_ENV = ("JIRA_URL", "JIRA_EMAIL", "JIRA_API_TOKEN", "JIRA_PROJECT_KEY")

    @classmethod
    def from_env(cls, env: dict | None = None) -> "JiraConfig":
        src = os.environ if env is None else env
        missing = [name for name in cls.REQUIRED_ENV if not (src.get(name) or "").strip()]
        if missing:
            raise JiraConfigError(
                "缺少 Jira 配置：" + "、".join(missing)
                + "（环境变量配置方式见 docs/jira-sync.md）")
        try:
            timeout = int(src.get("JIRA_TIMEOUT") or DEFAULT_TIMEOUT)
        except (TypeError, ValueError):
            raise JiraConfigError(f"JIRA_TIMEOUT 必须是整数：{src.get('JIRA_TIMEOUT')!r}")
        return cls(
            url=src["JIRA_URL"].strip().rstrip("/"),
            email=src["JIRA_EMAIL"].strip(),
            api_token=src["JIRA_API_TOKEN"].strip(),
            project_key=src["JIRA_PROJECT_KEY"].strip(),
            issue_type=(src.get("JIRA_ISSUE_TYPE") or DEFAULT_ISSUE_TYPE).strip(),
            timeout=timeout,
            verify_ssl=(src.get("JIRA_VERIFY_SSL") or "1").strip() not in ("0", "false", "False"),
        )

    @property
    def api_base(self) -> str:
        return f"{self.url}/rest/api/3"

    def masked(self) -> dict:
        """可安全写进日志/输出的配置摘要。"""
        return {"url": self.url, "project_key": self.project_key,
                "issue_type": self.issue_type, "email": self.email,
                "api_token": "***" if self.api_token else ""}


class JiraClient:
    """最小 Jira v3 客户端；一个实例复用一个 requests.Session。"""

    def __init__(self, config: JiraConfig, session: requests.Session | None = None):
        self.config = config
        self.session = session or requests.Session()
        self.session.auth = (config.email, config.api_token)
        self.session.headers.update({"Accept": "application/json",
                                     "Content-Type": "application/json"})
        self._closed = False

    # ---------- HTTP ----------
    def _request(self, method: str, path: str, payload: dict | None = None) -> dict:
        url = f"{self.config.api_base}{path}"
        try:
            resp = self.session.request(method, url, json=payload,
                                        timeout=self.config.timeout,
                                        verify=self.config.verify_ssl)
        except requests.RequestException as exc:
            raise JiraError(f"{method} {path} 请求失败：{exc}") from exc
        if resp.status_code >= 400:
            body = (resp.text or "").strip().replace("\n", " ")[:300]
            raise JiraError(f"{method} {path} 返回 {resp.status_code}：{body or '(空响应)'}")
        if not (resp.text or "").strip():
            return {}
        try:
            data = resp.json()
        except ValueError as exc:
            raise JiraError(f"{method} {path} 响应不是 JSON：{(resp.text or '')[:200]}") from exc
        if not isinstance(data, dict):
            raise JiraError(f"{method} {path} 响应结构异常：{type(data).__name__}")
        return data

    # ---------- 动作 ----------
    def create_issue(self, *, summary: str, description: str = "",
                     issue_type: str | None = None,
                     project_key: str | None = None,
                     fields: dict | None = None) -> str:
        """建单，返回 issue key（如 PLAT-42）。"""
        payload_fields = {
            "project": {"key": project_key or self.config.project_key},
            "issuetype": {"name": issue_type or self.config.issue_type},
            "summary": (summary or "").strip()[:255] or "(无标题)",
            "description": adf_doc(description),
        }
        if fields:
            payload_fields.update(fields)
        data = self._request("POST", "/issue", {"fields": payload_fields})
        key = data.get("key")
        if not key:
            raise JiraError(f"建单响应缺少 key：{str(data)[:200]}")
        return key

    def search(self, jql: str, *, limit: int = 100,
               fields: tuple[str, ...] = ("summary", "status", "updated")) -> list[dict]:
        """JQL 搜索（v3 POST /search），按 startAt 翻页直到 limit。"""
        out: list[dict] = []
        start_at = 0
        page_size = max(1, min(limit, 100))
        while len(out) < limit:
            data = self._request("POST", "/search", {
                "jql": jql, "startAt": start_at, "maxResults": page_size,
                "fields": list(fields),
            })
            issues = data.get("issues") or []
            if not isinstance(issues, list):
                raise JiraError("搜索响应 issues 不是列表")
            out.extend(issues)
            start_at += len(issues)
            total = data.get("total")
            if not issues or (isinstance(total, int) and start_at >= total):
                break
        return out[:limit]

    @staticmethod
    def issue_status(issue: dict) -> str:
        fields = issue.get("fields") or {}
        status = fields.get("status") or {}
        if isinstance(status, dict):
            return (status.get("name") or "").strip()
        return str(status or "").strip()

    @staticmethod
    def issue_summary(issue: dict) -> str:
        return ((issue.get("fields") or {}).get("summary") or "").strip()

    def close(self) -> None:
        if not self._closed:
            self.session.close()
            self._closed = True

    def __enter__(self) -> "JiraClient":
        return self

    def __exit__(self, *exc_info) -> None:
        self.close()
