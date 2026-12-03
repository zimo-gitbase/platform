"""``project`` command group and the global ``status`` command."""

from __future__ import annotations

import click

from ..core.config import ConfigError, update_config
from ..core.output import emit, json_mode, kv_table, pick, table
from ..core.projects import fetch_projects, require_project
from .common import call, print_success, project_option


@click.group("project")
def project_group() -> None:
    """项目列表、创建、默认项目与项目级报告。"""


@project_group.command("list")
@click.pass_context
def project_list(ctx: click.Context) -> None:
    """列出当前账号可见的项目。"""
    payload = call(ctx, "GET", "/api/projects/")
    if json_mode(ctx):
        return emit(ctx, payload)
    rows = [p for p in pick(payload, "projects") if isinstance(p, dict)]
    if not rows:
        click.echo("（没有项目）")
        return
    current = ctx.obj.get("project_id")
    click.echo(
        table(
            ["ID", "名称", "Key", "角色", "可写"],
            [
                [
                    ("* " if p.get("id") == current else "  ") + str(p.get("id")),
                    p.get("name", ""),
                    p.get("key", ""),
                    p.get("role", ""),
                    "是" if p.get("can_write") else "否",
                ]
                for p in rows
            ],
            max_width=40,
        )
    )
    if current:
        click.echo("\n* 为当前默认项目")


@project_group.command("create")
@click.option("--name", required=True, help="项目名称")
@click.option("--key", required=True, help="项目唯一 Key（如 BMUSIC）")
@click.option("--description", default="", help="项目描述")
@click.option("--allowed-host", "allowed_hosts", multiple=True, help="允许的测试目标主机，可重复")
@click.pass_context
def project_create(
    ctx: click.Context, name: str, key: str, description: str, allowed_hosts: tuple[str, ...]
) -> None:
    """创建项目。"""
    payload = call(
        ctx,
        "POST",
        "/api/projects/",
        data={
            "name": name,
            "key": key,
            "description": description,
            "allowed_hosts": list(allowed_hosts),
        },
    )
    print_success(
        ctx,
        payload,
        f"项目已创建：#{payload.get('id')} {payload.get('name')}（{payload.get('key')}）",
    )


@project_group.command("use")
@click.argument("project_ref")
@click.pass_context
def project_use(ctx: click.Context, project_ref: str) -> None:
    """把某个项目设为默认项目（可用 ID 或 Key）。"""
    try:
        projects = fetch_projects(ctx.obj["client"])
    except Exception as exc:  # noqa: BLE001 - converted to a CLI error
        raise click.ClickException(str(exc)) from exc
    match = None
    for project in projects:
        if str(project.get("id")) == project_ref or str(project.get("key", "")).strip() == project_ref.strip():
            match = project
            break
    if match is None:
        choices = "，".join(f"{p.get('id')}={p.get('name')}" for p in projects[:12])
        raise click.ClickException(f"找不到项目 {project_ref!r}。可用项目：{choices or '（无）'}")
    try:
        update_config(project_id=int(match["id"]))
    except (OSError, ConfigError) as exc:
        raise click.ClickException(f"保存默认项目失败：{exc}") from exc
    print_success(
        ctx,
        {"project_id": match["id"], "name": match.get("name"), "key": match.get("key")},
        f"默认项目已设为 #{match['id']} {match.get('name')}",
    )


@project_group.command("current")
@click.pass_context
def project_current(ctx: click.Context) -> None:
    """显示当前解析到的默认项目。"""
    try:
        pid = require_project(ctx)
    except click.ClickException:
        if json_mode(ctx):
            return emit(ctx, {"project_id": None})
        click.echo("未设置默认项目：运行 project use <id> 或使用 --project <id>。")
        return
    try:
        projects = fetch_projects(ctx.obj["client"])
    except Exception:
        projects = []
    match = next((p for p in projects if p.get("id") == pid), None)
    if json_mode(ctx):
        return emit(ctx, {"project_id": pid, "project": match})
    if match:
        click.echo(
            kv_table(
                [
                    ("ID", pid),
                    ("名称", match.get("name", "")),
                    ("Key", match.get("key", "")),
                    ("角色", match.get("role", "")),
                ]
            )
        )
    else:
        click.echo(f"当前项目：#{pid}")


@project_group.command("health")
@click.pass_context
def project_health(ctx: click.Context) -> None:
    """检查后端与数据库健康状态。"""
    payload = call(ctx, "GET", "/api/health/")
    if json_mode(ctx):
        return emit(ctx, payload)
    ok = payload.get("status") == "ok"
    click.echo(
        click.style("✓ ", fg="green", bold=True) + "后端可用"
        if ok
        else click.style("✗ ", fg="red", bold=True) + "后端异常"
    )
    click.echo(f"database: {'ok' if payload.get('database') else 'unavailable'}")


@project_group.command("overview")
@project_option
@click.pass_context
def project_overview(ctx: click.Context, project_id: int | None) -> None:
    """汇总项目的需求、用例与缺陷数量。"""
    pid = require_project(ctx, project_id)
    requirements = call(ctx, "GET", f"/api/projects/{pid}/requirements/")
    testcases = call(ctx, "GET", f"/api/projects/{pid}/testcases/", params={"limit": 1})
    defects = call(ctx, "GET", f"/api/projects/{pid}/defects/", params={"limit": 1})
    payload = {
        "project_id": pid,
        "requirements": len(pick(requirements, "requirements")),
        "testcases": testcases.get("total", 0) if isinstance(testcases, dict) else 0,
        "defects": defects.get("total", 0) if isinstance(defects, dict) else 0,
    }
    if json_mode(ctx):
        return emit(ctx, payload)
    click.echo(
        kv_table(
            [
                ("项目", f"#{pid}"),
                ("需求", payload["requirements"]),
                ("测试用例", payload["testcases"]),
                ("缺陷", payload["defects"]),
            ]
        )
    )


@project_group.command("report")
@project_option
@click.pass_context
def project_report(ctx: click.Context, project_id: int | None) -> None:
    """项目质量报告（执行通过率、覆盖率、缺陷分布）。"""
    pid = require_project(ctx, project_id)
    payload = call(ctx, "GET", f"/api/projects/{pid}/report/")
    if json_mode(ctx):
        return emit(ctx, payload)

    project = payload.get("project") or {}
    counts = payload.get("counts") or {}
    executions = payload.get("executions") or {}
    coverage = payload.get("coverage") or {}
    defect_status = payload.get("defects_by_status") or {}
    pass_rate = float(executions.get("pass_rate") or 0) * 100
    coverage_rate = float(coverage.get("rate") or 0) * 100
    click.echo(click.style(f"{project.get('name', '')}（{project.get('key', '')}）", bold=True))
    click.echo(
        kv_table(
            [
                ("需求 / 用例 / 缺陷", f"{counts.get('requirements', 0)} / {counts.get('testcases', 0)} / {counts.get('defects', 0)}"),
                ("执行", f"{executions.get('total', 0)} 次，通过 {executions.get('passed', 0)}，失败 {executions.get('failed', 0)}"),
                ("通过率", f"{pass_rate:.1f}%"),
                ("需求覆盖", f"{coverage_rate:.1f}%（{coverage.get('covered', 0)}/{coverage.get('requirements', 0)}）"),
                ("缺陷状态", "，".join(f"{k}={v}" for k, v in defect_status.items()) or "（无）"),
            ]
        )
    )
    orphans = payload.get("orphan_defects") or []
    if orphans:
        click.echo(f"\n孤立缺陷（未关联需求）：{len(orphans)}")
        click.echo(
            table(
                ["编号", "标题", "状态"],
                [[d.get("code", ""), d.get("title", ""), d.get("status", "")] for d in orphans[:10]],
                max_width=60,
            )
        )


# ---------------------------------------------------------------------------
# members
# ---------------------------------------------------------------------------


@project_group.group("members")
def members_group() -> None:
    """项目成员管理。"""


@members_group.command("list")
@project_option
@click.pass_context
def members_list(ctx: click.Context, project_id: int | None) -> None:
    """列出项目成员。"""
    pid = require_project(ctx, project_id)
    payload = call(ctx, "GET", f"/api/projects/{pid}/members")
    if json_mode(ctx):
        return emit(ctx, payload)
    rows = payload.get("members") or []
    click.echo(f"Owner：{payload.get('owner', '')}")
    if rows:
        click.echo(
            table(
                ["用户 ID", "用户名", "角色"],
                [[m.get("user_id"), m.get("username"), m.get("role")] for m in rows],
            )
        )
    else:
        click.echo("（无成员）")


@members_group.command("add")
@project_option
@click.option("--username", "-u", required=True, help="已存在的平台用户名")
@click.option("--role", type=click.Choice(["owner", "admin", "tester", "viewer"]), default="tester")
@click.pass_context
def members_add(ctx: click.Context, project_id: int | None, username: str, role: str) -> None:
    """添加或更新项目成员。"""
    pid = require_project(ctx, project_id)
    payload = call(
        ctx, "POST", f"/api/projects/{pid}/members", data={"username": username, "role": role}
    )
    print_success(ctx, payload, f"成员 {username} 已设为 {role}")


@members_group.command("remove")
@project_option
@click.option("--user-id", type=int, required=True, help="要移除的用户 ID")
@click.pass_context
def members_remove(ctx: click.Context, project_id: int | None, user_id: int) -> None:
    """移除项目成员。"""
    pid = require_project(ctx, project_id)
    payload = call(
        ctx, "DELETE", f"/api/projects/{pid}/members", data={"user_id": user_id}
    )
    print_success(ctx, payload, f"用户 #{user_id} 已移出项目")


# ---------------------------------------------------------------------------
# status
# ---------------------------------------------------------------------------


@click.command("status")
@project_option
@click.pass_context
def status_cmd(ctx: click.Context, project_id: int | None) -> None:
    """一次性检查后端、登录状态、默认项目与资产规模。"""
    health = call(ctx, "GET", "/api/health/")
    me = call(ctx, "GET", "/api/auth/me")
    projects = call(ctx, "GET", "/api/projects/")
    pid = project_id or ctx.obj.get("project_id")
    counts = None
    if pid:
        try:
            requirements = call(ctx, "GET", f"/api/projects/{pid}/requirements/")
            testcases = call(ctx, "GET", f"/api/projects/{pid}/testcases/", params={"limit": 1})
            defects = call(ctx, "GET", f"/api/projects/{pid}/defects/", params={"limit": 1})
            counts = {
                "requirements": len(pick(requirements, "requirements")),
                "testcases": testcases.get("total", 0) if isinstance(testcases, dict) else 0,
                "defects": defects.get("total", 0) if isinstance(defects, dict) else 0,
            }
        except click.ClickException:
            counts = None

    payload = {
        "base_url": ctx.obj["base_url"],
        "health": health,
        "auth": me,
        "project_id": pid,
        "project_count": len(pick(projects, "projects")),
        "counts": counts,
    }
    if json_mode(ctx):
        return emit(ctx, payload)

    healthy = health.get("status") == "ok"
    click.echo(
        click.style("● ", fg="green" if healthy else "red")
        + f"后端 {ctx.obj['base_url']}：{'可用' if healthy else '异常'}"
    )
    click.echo(f"● 账号：{me.get('username') or '免登录/未登录'}（需登录：{'是' if me.get('auth_required') else '否'}）")
    click.echo(f"● 默认项目：{pid or '未设置'}（共 {len(pick(projects, 'projects'))} 个项目）")
    if counts:
        click.echo(
            f"● 资产：需求 {counts['requirements']}，用例 {counts['testcases']}，缺陷 {counts['defects']}"
        )
