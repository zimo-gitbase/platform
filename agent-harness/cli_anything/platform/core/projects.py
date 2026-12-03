"""Project context resolution.

Most platform endpoints are project-scoped. The CLI resolves the project in this
order: explicit ``--project``/``-p`` flag, ``PLATFORM_PROJECT`` env var, saved
``project_id`` in config. If none is set and the account owns exactly one
project, that project is used; otherwise the error lists valid choices.
"""

from __future__ import annotations

from typing import Any

import click

from .client import PlatformClient, PlatformError


def fetch_projects(client: PlatformClient) -> list[dict[str, Any]]:
    payload = client.get("/api/projects/")
    rows = payload.get("projects") if isinstance(payload, dict) else None
    return rows if isinstance(rows, list) else []


def require_project(ctx: click.Context, explicit: int | None = None) -> int:
    if explicit:
        return int(explicit)
    configured = (ctx.obj or {}).get("project_id")
    if configured:
        return int(configured)

    client: PlatformClient = ctx.obj["client"]
    try:
        projects = fetch_projects(client)
    except PlatformError as exc:
        raise click.ClickException(str(exc)) from exc

    if len(projects) == 1:
        return int(projects[0]["id"])
    if not projects:
        raise click.ClickException("当前账号没有可用项目：请先运行 project create --name ... --key ...")
    choices = "，".join(f"{p['id']}={p.get('name', '')}" for p in projects[:12])
    raise click.ClickException(
        "未指定项目：请使用 --project <id>，或运行 project use <id> 设为默认。"
        f"可用项目：{choices}"
    )
