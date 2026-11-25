import json
import logging
import os
import urllib.request
from typing import Any

logger = logging.getLogger(__name__)


def format_gate_markdown(verdict: str, summary: dict[str, Any]) -> str:
    passed = summary.get("passed", 0)
    failed = summary.get("failed", 0)
    new_defects = summary.get("new_defects", 0)
    icon = "✅" if verdict == "pass" else ("⚠️" if verdict == "conditional" else "❌")
    return (
        f"## {icon} 智能测试平台门禁结果：`{verdict.upper()}`\n\n"
        f"- **通过用例**：{passed}\n"
        f"- **失败用例**：{failed}\n"
        f"- **本轮新增缺陷**：{new_defects}\n"
    )


def post_github_pr_comment(
    repo: str,
    pr_number: int,
    body: str,
    token: str = "",
) -> dict[str, Any]:
    """向 GitHub PR 回写门禁评论（repo 格式：owner/name）。"""
    auth_token = token or os.environ.get("GITHUB_TOKEN", "")
    if not auth_token:
        return {"ok": False, "provider": "github", "error": "未配置 GITHUB_TOKEN"}
    url = f"https://api.github.com/repos/{repo}/issues/{pr_number}/comments"
    req = urllib.request.Request(
        url,
        data=json.dumps({"body": body}, ensure_ascii=False).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {auth_token}",
            "Accept": "application/vnd.github+json",
            "Content-Type": "application/json; charset=utf-8",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=10) as resp:
        return {"ok": True, "provider": "github", "status": resp.status}


def post_gitlab_mr_comment(
    base_url: str,
    project_id: str | int,
    mr_iid: int,
    body: str,
    token: str = "",
) -> dict[str, Any]:
    """向 GitLab MR 回写门禁评论。"""
    auth_token = token or os.environ.get("GITLAB_TOKEN", "")
    if not auth_token:
        return {"ok": False, "provider": "gitlab", "error": "未配置 GITLAB_TOKEN"}
    clean_base = base_url.rstrip("/")
    url = f"{clean_base}/api/v4/projects/{project_id}/merge_requests/{mr_iid}/notes"
    req = urllib.request.Request(
        url,
        data=json.dumps({"body": body}, ensure_ascii=False).encode("utf-8"),
        headers={
            "PRIVATE-TOKEN": auth_token,
            "Content-Type": "application/json; charset=utf-8",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=10) as resp:
        return {"ok": True, "provider": "gitlab", "status": resp.status}
