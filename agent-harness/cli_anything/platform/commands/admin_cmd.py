"""Operations commands: audit logs, maintenance, scheduler and task checks."""

from __future__ import annotations

from typing import Any

import click

from ..core.output import emit, json_mode, kv_table, pick, table
from ..core.parsing import load_json_object
from .common import call, print_success, project_id as resolve_pid, project_option


@click.group("admin")
def admin_group() -> None:
    """运维：审计、备份、调度器、巡检任务与门禁排期。"""


# ---------------------------------------------------------------------------
# audit
# ---------------------------------------------------------------------------


@admin_group.group("audit")
def audit_group() -> None:
    """审计日志。"""


@audit_group.command("list")
@click.option("--limit", type=int, default=50, show_default=True)
@click.option("--action", default=None, help="按动作过滤，如 defect.status_change")
@click.option("--project", "project_filter", type=int, default=None, help="只看某项目")
@click.pass_context
def audit_list(
    ctx: click.Context, limit: int, action: str | None, project_filter: int | None
) -> None:
    payload = call(
        ctx,
        "GET",
        "/api/audit-logs",
        params={"limit": limit, "action": action, "project_id": project_filter},
    )
    if json_mode(ctx):
        return emit(ctx, payload)
    rows = [r for r in pick(payload, "logs") if isinstance(r, dict)]
    if not rows:
        click.echo("（没有审计日志）")
        return
    click.echo(
        table(
            ["ID", "时间", "操作者", "动作", "对象"],
            [
                [
                    r.get("id"),
                    (r.get("created_at") or "")[:19],
                    r.get("actor") or "—",
                    r.get("action"),
                    f"{r.get('object_type')}:{r.get('object_id')}",
                ]
                for r in rows
            ],
            max_width=40,
        )
    )


# ---------------------------------------------------------------------------
# maintenance
# ---------------------------------------------------------------------------


@admin_group.group("maintenance")
def maintenance_group() -> None:
    """备份与数据清理。"""


@maintenance_group.command("show")
@click.pass_context
def maintenance_show(ctx: click.Context) -> None:
    """查看备份列表与数据库类型。"""
    payload = call(ctx, "GET", "/api/maintenance")
    if json_mode(ctx):
        return emit(ctx, payload)
    click.echo(f"备份目录：{payload.get('dir')}")
    click.echo(f"数据库：{payload.get('db_engine')}")
    rows = payload.get("backups") or []
    if rows:
        click.echo(
            table(
                ["文件", "大小", "时间"],
                [[b.get("name"), b.get("size"), b.get("mtime")] for b in rows],
                max_width=60,
            )
        )
    else:
        click.echo("（暂无备份）")


@maintenance_group.command("backup")
@click.option("--keep", type=int, default=7, show_default=True, help="保留份数")
@click.pass_context
def maintenance_backup(ctx: click.Context, keep: int) -> None:
    """立即备份 SQLite 数据库。"""
    payload = call(ctx, "POST", "/api/maintenance", data={"action": "backup", "keep": keep})
    print_success(ctx, payload, f"备份完成：{payload.get('name') or payload}")


@maintenance_group.command("prune")
@click.option("--days", type=int, default=30, show_default=True)
@click.option("--confirm", is_flag=True, help="真正删除（默认只预览）")
@click.pass_context
def maintenance_prune(ctx: click.Context, days: int, confirm: bool) -> None:
    """清理旧执行记录（默认 dry-run）。"""
    payload = call(
        ctx,
        "POST",
        "/api/maintenance",
        data={"action": "prune", "days": days, "confirm": confirm},
    )
    if json_mode(ctx):
        return emit(ctx, payload)
    click.echo(("已删除 " if confirm else "将删除 ") + str(payload.get("deleted", payload)))


# ---------------------------------------------------------------------------
# scheduler
# ---------------------------------------------------------------------------


@admin_group.group("scheduler")
def scheduler_group() -> None:
    """定时调度器。"""


@scheduler_group.command("status")
@click.pass_context
def scheduler_status(ctx: click.Context) -> None:
    payload = call(ctx, "GET", "/api/scheduler/status")
    if json_mode(ctx):
        return emit(ctx, payload)
    click.echo(
        kv_table(
            [
                ("运行中", "是" if payload.get("running") else "否"),
                ("最近心跳", payload.get("last_check_at") or "—"),
                ("下次任务", payload.get("next_due_at") or "—"),
                ("逾期计划", payload.get("overdue", 0)),
                ("漏跑次数", payload.get("missed_run_count", 0)),
                ("提示", payload.get("message") or "—"),
            ]
        )
    )


@scheduler_group.command("missed")
@click.pass_context
def scheduler_missed(ctx: click.Context) -> None:
    payload = call(ctx, "GET", "/api/scheduler/missed-runs")
    if json_mode(ctx):
        return emit(ctx, payload)
    rows = payload.get("missed_runs") or []
    if not rows:
        click.echo("（没有漏跑记录）")
        return
    click.echo(
        table(
            ["计划", "项目", "预期时间", "延迟(秒)"],
            [
                [r.get("plan_name"), r.get("project_id"), r.get("expected_at"), r.get("delay_seconds")]
                for r in rows
            ],
            max_width=40,
        )
    )


# ---------------------------------------------------------------------------
# task checks
# ---------------------------------------------------------------------------


@admin_group.group("task-check")
def task_check_group() -> None:
    """项目巡检任务。"""


@task_check_group.command("list")
@project_option
@click.pass_context
def task_check_list(ctx: click.Context, project_id: int | None) -> None:
    pid = resolve_pid(ctx, project_id)
    payload = call(ctx, "GET", f"/api/projects/{pid}/task-checks")
    if json_mode(ctx):
        return emit(ctx, payload)
    rows = [r for r in pick(payload, "checks") if isinstance(r, dict)]
    if not rows:
        click.echo("（没有巡检任务）")
        return
    click.echo(
        table(
            ["ID", "名称", "类型", "间隔", "启用", "最近状态"],
            [
                [r.get("id"), r.get("name"), r.get("kind"), f"{r.get('interval_minutes')}m", "是" if r.get("enabled") else "否", r.get("last_status") or "—"]
                for r in rows
            ],
            max_width=40,
        )
    )


@task_check_group.command("create")
@project_option
@click.option("--name", required=True)
@click.option("--kind", default="sql_absent", show_default=True)
@click.option("--config", "config_raw", default=None, help="配置 JSON 或 @file.json")
@click.option("--interval-minutes", type=int, default=15, show_default=True)
@click.option("--disabled", is_flag=True)
@click.pass_context
def task_check_create(
    ctx: click.Context,
    project_id: int | None,
    name: str,
    kind: str,
    config_raw: str | None,
    interval_minutes: int,
    disabled: bool,
) -> None:
    pid = resolve_pid(ctx, project_id)
    payload = call(
        ctx,
        "POST",
        f"/api/projects/{pid}/task-checks",
        data={
            "name": name,
            "kind": kind,
            "config": load_json_object(config_raw, label="config"),
            "interval_minutes": interval_minutes,
            "enabled": not disabled,
        },
    )
    print_success(ctx, payload, f"巡检任务已创建：#{payload.get('id')}")


@task_check_group.command("run")
@click.argument("check_id", type=int)
@click.pass_context
def task_check_run(ctx: click.Context, check_id: int) -> None:
    payload = call(ctx, "POST", f"/api/task-checks/{check_id}/run", data={})
    emit(ctx, payload)


@task_check_group.command("delete")
@click.argument("check_id", type=int)
@click.pass_context
def task_check_delete(ctx: click.Context, check_id: int) -> None:
    payload = call(ctx, "DELETE", f"/api/task-checks/{check_id}")
    print_success(ctx, payload, f"巡检任务 #{check_id} 已删除")


# ---------------------------------------------------------------------------
# gate schedule & process audit
# ---------------------------------------------------------------------------


@admin_group.command("gate-schedule")
@project_option
@click.option("--enable/--disable", default=None)
@click.option("--interval-hours", type=int, default=None)
@click.option("--min-coverage", type=float, default=None)
@click.pass_context
def gate_schedule(
    ctx: click.Context,
    project_id: int | None,
    enable: bool | None,
    interval_hours: int | None,
    min_coverage: float | None,
) -> None:
    """查看或更新门禁定时评估。"""
    pid = resolve_pid(ctx, project_id)
    data: dict[str, Any] = {}
    if enable is not None:
        data["enabled"] = enable
    if interval_hours is not None:
        data["interval_hours"] = interval_hours
    if min_coverage is not None:
        data["min_coverage"] = min_coverage
    if data:
        payload = call(ctx, "POST", f"/api/projects/{pid}/gate-schedule", data=data)
    else:
        payload = call(ctx, "GET", f"/api/projects/{pid}/gate-schedule")
    if json_mode(ctx):
        return emit(ctx, payload)
    click.echo(
        kv_table(
            [
                ("启用", "是" if payload.get("enabled") else "否"),
                ("间隔（小时）", payload.get("interval_hours")),
                ("最低覆盖率", payload.get("min_coverage")),
                ("最近门禁", (payload.get("last_decision") or {}).get("verdict") or "—"),
            ]
        )
    )


@admin_group.command("process-audit")
@project_option
@click.pass_context
def process_audit(ctx: click.Context, project_id: int | None) -> None:
    """ISO/过程审计结果。"""
    pid = resolve_pid(ctx, project_id)
    payload = call(ctx, "GET", f"/api/projects/{pid}/process-audit")
    emit(ctx, payload)
