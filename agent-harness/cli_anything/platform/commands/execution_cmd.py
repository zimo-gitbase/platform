"""Execution domains: plans, pipelines and specialized runs."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import click

from ..core.output import emit, json_mode, pick, table
from ..core.parsing import load_json_object
from .common import (
    call,
    download,
    print_success,
    project_id as resolve_pid,
    project_option,
    show_detail,
)


# ---------------------------------------------------------------------------
# plan
# ---------------------------------------------------------------------------


@click.group("plan")
def plan_group() -> None:
    """测试计划：创建、执行、定时调度。"""


@plan_group.command("list")
@project_option
@click.pass_context
def plan_list(ctx: click.Context, project_id: int | None) -> None:
    """列出测试计划。"""
    pid = resolve_pid(ctx, project_id)
    payload = call(ctx, "GET", f"/api/projects/{pid}/plans/")
    rows = [p for p in pick(payload, "plans") if isinstance(p, dict)]
    if json_mode(ctx):
        return emit(ctx, payload)
    if not rows:
        click.echo("（没有测试计划）")
        return
    click.echo(
        table(
            ["ID", "名称", "用例数", "调度", "下次执行"],
            [
                [
                    p.get("id"),
                    p.get("name"),
                    len((p.get("snapshot") or {}).get("cases") or []),
                    "开启" if p.get("schedule_enabled") else "关闭",
                    p.get("next_run_at") or "—",
                ]
                for p in rows
            ],
            max_width=40,
        )
    )


@plan_group.command("create")
@project_option
@click.option("--name", required=True, help="计划名称")
@click.option("--case", "case_ids", type=int, multiple=True, required=True, help="用例 ID，可重复")
@click.pass_context
def plan_create(
    ctx: click.Context, project_id: int | None, name: str, case_ids: tuple[int, ...]
) -> None:
    """创建测试计划（快照当前用例版本）。"""
    pid = resolve_pid(ctx, project_id)
    payload = call(
        ctx,
        "POST",
        f"/api/projects/{pid}/plans/",
        data={"name": name, "testcase_ids": list(case_ids)},
    )
    print_success(
        ctx,
        payload,
        f"计划已创建：#{payload.get('plan_id')}，包含 {len(payload.get('snapshot', {}).get('cases') or [])} 条用例",
    )


@plan_group.command("run")
@click.argument("plan_id", type=int)
@click.option("--base-url", default="", help="被测服务地址")
@click.option("--browser", "browsers", multiple=True, help="矩阵浏览器：chromium/firefox/webkit")
@click.option("--device", "devices", multiple=True, help="矩阵设备，可重复")
@click.pass_context
def plan_run(
    ctx: click.Context,
    plan_id: int,
    base_url: str,
    browsers: tuple[str, ...],
    devices: tuple[str, ...],
) -> None:
    """执行测试计划（可选浏览器/设备矩阵）。"""
    data: dict[str, Any] = {"base_url": base_url}
    if browsers:
        data["browsers"] = list(browsers)
    if devices:
        data["devices"] = list(devices)
    payload = call(ctx, "POST", f"/api/plans/{plan_id}/run", data=data)
    if json_mode(ctx):
        return emit(ctx, payload)
    click.echo(f"计划执行完成：{payload.get('passed', 0)} 通过 / {payload.get('failed', 0)} 失败")
    if payload.get("total") is not None:
        click.echo(f"总计 {payload.get('total')} 条")


@plan_group.command("schedule")
@click.argument("plan_id", type=int)
@click.option("--enable/--disable", default=None, help="开启或关闭调度（必须指定一个）")
@click.option("--type", "schedule_type", type=click.Choice(["daily", "weekly", "interval"]), default=None)
@click.option("--time", "schedule_time", default=None, help="执行时刻，如 02:00")
@click.option("--interval-hours", type=int, default=None, help="interval 模式的间隔小时")
@click.option("--base-url", default=None, help="调度执行时的被测地址")
@click.pass_context
def plan_schedule(
    ctx: click.Context,
    plan_id: int,
    enable: bool | None,
    schedule_type: str | None,
    schedule_time: str | None,
    interval_hours: int | None,
    base_url: str | None,
) -> None:
    """配置计划定时调度。"""
    if enable is None:
        raise click.ClickException("请指定 --enable 或 --disable")
    data: dict[str, Any] = {"enabled": enable}
    if schedule_type:
        data["type"] = schedule_type
    if schedule_time:
        data["time"] = schedule_time
    if interval_hours is not None:
        data["interval_hours"] = interval_hours
    if base_url is not None:
        data["base_url"] = base_url
    payload = call(ctx, "POST", f"/api/plans/{plan_id}/schedule", data=data)
    print_success(
        ctx,
        payload,
        f"调度已{'开启' if enable else '关闭'}"
        + (f"，下次执行 {payload.get('next_run_at')}" if payload.get("next_run_at") else ""),
    )


# ---------------------------------------------------------------------------
# pipeline
# ---------------------------------------------------------------------------


@click.group("pipeline")
def pipeline_group() -> None:
    """一键全流程流水线。"""


@pipeline_group.command("list")
@project_option
@click.pass_context
def pipeline_list(ctx: click.Context, project_id: int | None) -> None:
    """列出流水线运行。"""
    pid = resolve_pid(ctx, project_id)
    payload = call(ctx, "GET", f"/api/projects/{pid}/pipeline-runs")
    if json_mode(ctx):
        return emit(ctx, payload)
    rows = [r for r in pick(payload, "runs") if isinstance(r, dict)]
    if not rows:
        click.echo("（没有流水线运行）")
        return
    click.echo(
        table(
            ["ID", "名称", "状态", "结论"],
            [[r.get("id"), r.get("name"), r.get("status"), r.get("verdict") or "—"] for r in rows],
            max_width=48,
        )
    )


@pipeline_group.command("create")
@project_option
@click.option("--name", default="", help="运行名称")
@click.option("--config", "config_raw", default=None, help="流水线配置 JSON 或 @file.json")
@click.pass_context
def pipeline_create(
    ctx: click.Context, project_id: int | None, name: str, config_raw: str | None
) -> None:
    """启动一次全流程流水线。"""
    pid = resolve_pid(ctx, project_id)
    payload = call(
        ctx,
        "POST",
        f"/api/projects/{pid}/pipeline-runs",
        data={"name": name, "config": load_json_object(config_raw, label="config")},
    )
    print_success(ctx, payload, f"流水线已启动：#{payload.get('id')}，状态 {payload.get('status')}")


@pipeline_group.command("get")
@click.argument("run_id", type=int)
@click.pass_context
def pipeline_get(ctx: click.Context, run_id: int) -> None:
    """查看流水线详情与各阶段状态。"""
    payload = call(ctx, "GET", f"/api/pipeline-runs/{run_id}")
    if json_mode(ctx):
        return emit(ctx, payload)
    stages = payload.get("stages") or []
    show_detail(
        ctx,
        payload,
        title=f"流水线 #{payload.get('id')} · {payload.get('name')}",
        fields=[
            ("状态", payload.get("status")),
            ("结论", payload.get("verdict") or "—"),
            ("项目", payload.get("project")),
            ("开始", payload.get("started_at") or payload.get("created_at") or "—"),
        ],
        sections=[
            (
                "阶段",
                ["阶段", "状态", "摘要"],
                [
                    [
                        s.get("name") or s.get("key"),
                        s.get("status"),
                        ", ".join(f"{k}={v}" for k, v in (s.get("summary") or {}).items())[:80],
                    ]
                    for s in stages
                ],
            ),
        ],
    )


@pipeline_group.command("report")
@click.argument("run_id", type=int)
@click.option("--format", "fmt", type=click.Choice(["md", "html"]), default="md", show_default=True)
@click.option("--output", "-o", type=click.Path(dir_okay=False), default=None, help="写入文件")
@click.pass_context
def pipeline_report(ctx: click.Context, run_id: int, fmt: str, output: str | None) -> None:
    """导出流水线报告（Markdown/HTML）。"""
    raw = download(ctx, f"/api/pipeline-runs/{run_id}/report", params={"format": fmt})
    if output:
        path = Path(output).expanduser()
        path.write_bytes(raw)
        print_success(ctx, {"output": str(path), "bytes": len(raw)}, f"报告已写入 {path}")
        return
    click.echo(raw.decode("utf-8", errors="replace"))


@pipeline_group.command("brief")
@project_option
@click.option("--run", "run_id", type=int, default=None, help="基于某次流水线生成")
@click.pass_context
def pipeline_brief(ctx: click.Context, project_id: int | None, run_id: int | None) -> None:
    """生成主管简报。"""
    pid = resolve_pid(ctx, project_id)
    data = {"pipeline_run_id": run_id} if run_id else {}
    payload = call(ctx, "POST", f"/api/projects/{pid}/supervisor/brief", data=data)
    if json_mode(ctx):
        return emit(ctx, payload)
    click.echo(payload.get("summary") or payload.get("content") or payload)


@pipeline_group.command("briefs")
@project_option
@click.pass_context
def pipeline_briefs(ctx: click.Context, project_id: int | None) -> None:
    """列出最近的主管简报。"""
    pid = resolve_pid(ctx, project_id)
    payload = call(ctx, "GET", f"/api/projects/{pid}/supervisor/briefs")
    emit(ctx, payload)


# ---------------------------------------------------------------------------
# run (specialized executions)
# ---------------------------------------------------------------------------


@click.group("run")
def run_group() -> None:
    """专项执行：性能、安全、混沌、Fuzz、覆盖率补全、探索式测试。"""


@run_group.group("perf")
def perf_group() -> None:
    """性能测试（k6 / lighthouse）。"""


@perf_group.command("list")
@project_option
@click.pass_context
def perf_list(ctx: click.Context, project_id: int | None) -> None:
    pid = resolve_pid(ctx, project_id)
    payload = call(ctx, "GET", f"/api/projects/{pid}/perf-runs")
    if json_mode(ctx):
        return emit(ctx, payload)
    rows = [r for r in pick(payload, "runs") if isinstance(r, dict)]
    if not rows:
        click.echo("（没有性能运行）")
        return
    click.echo(
        table(
            ["ID", "类型", "目标", "状态", "p95(ms)"],
            [
                [
                    r.get("id"),
                    r.get("kind"),
                    r.get("target_url"),
                    r.get("status"),
                    (r.get("metrics") or {}).get("p95_ms", "—"),
                ]
                for r in rows
            ],
            max_width=46,
        )
    )


@perf_group.command("create")
@project_option
@click.option("--target-url", required=True, help="被测 URL")
@click.option("--kind", type=click.Choice(["k6", "lighthouse"]), default="k6", show_default=True)
@click.option("--vus", type=int, default=10, show_default=True)
@click.option("--duration", "duration_s", type=int, default=30, show_default=True)
@click.option("--p95-ms", type=float, default=500.0, show_default=True)
@click.option("--error-rate-max", type=float, default=0.01, show_default=True)
@click.option("--method", default="GET", show_default=True)
@click.option("--data", "raw", default=None, help="额外 JSON 参数或 @file.json")
@click.pass_context
def perf_create(
    ctx: click.Context,
    project_id: int | None,
    target_url: str,
    kind: str,
    vus: int,
    duration_s: int,
    p95_ms: float,
    error_rate_max: float,
    method: str,
    raw: str | None,
) -> None:
    pid = resolve_pid(ctx, project_id)
    data = {
        **load_json_object(raw),
        "target_url": target_url,
        "kind": kind,
        "vus": vus,
        "duration_s": duration_s,
        "p95_ms": p95_ms,
        "error_rate_max": error_rate_max,
        "method": method,
    }
    payload = call(ctx, "POST", f"/api/projects/{pid}/perf-runs", data=data)
    print_success(ctx, payload, f"性能测试完成：{payload.get('status')}（{payload.get('note', '')}）")


@run_group.group("security")
def security_group() -> None:
    """安全扫描（zap/semgrep/osv/gitleaks/nuclei）。"""


@security_group.command("list")
@project_option
@click.pass_context
def security_list(ctx: click.Context, project_id: int | None) -> None:
    pid = resolve_pid(ctx, project_id)
    payload = call(ctx, "GET", f"/api/projects/{pid}/security-runs")
    if json_mode(ctx):
        return emit(ctx, payload)
    rows = [r for r in pick(payload, "runs") if isinstance(r, dict)]
    if not rows:
        click.echo("（没有安全扫描）")
        return
    click.echo(
        table(
            ["ID", "引擎", "目标", "状态", "发现"],
            [
                [r.get("id"), r.get("engine"), r.get("target"), r.get("status"), len(r.get("findings") or [])]
                for r in rows
            ],
            max_width=46,
        )
    )


@security_group.command("create")
@project_option
@click.option(
    "--engine",
    type=click.Choice(["zap", "semgrep", "osv", "gitleaks", "nuclei"]),
    required=True,
)
@click.option("--target", required=True, help="URL 或服务器本地目录")
@click.pass_context
def security_create(ctx: click.Context, project_id: int | None, engine: str, target: str) -> None:
    pid = resolve_pid(ctx, project_id)
    payload = call(
        ctx,
        "POST",
        f"/api/projects/{pid}/security-runs",
        data={"engine": engine, "target": target},
    )
    print_success(
        ctx,
        payload,
        f"扫描完成：{payload.get('status')}，发现 {len(payload.get('findings') or [])} 项",
    )


@security_group.command("baseline")
@project_option
@click.option("--engine", type=click.Choice(["zap", "semgrep", "osv", "gitleaks", "nuclei"]), default=None)
@click.pass_context
def security_baseline(ctx: click.Context, project_id: int | None, engine: str | None) -> None:
    """查看或设置安全基线（不传 --engine 时查看）。"""
    pid = resolve_pid(ctx, project_id)
    if engine:
        payload = call(
            ctx,
            "POST",
            f"/api/projects/{pid}/security-baseline",
            data={"engine": engine},
        )
    else:
        payload = call(ctx, "GET", f"/api/projects/{pid}/security-baseline")
    emit(ctx, payload)


@security_group.command("analyze")
@click.argument("run_id", type=int)
@click.pass_context
def security_analyze(ctx: click.Context, run_id: int) -> None:
    """用 AI 分析一次安全扫描。"""
    payload = call(ctx, "POST", f"/api/security-runs/{run_id}/ai-analyze")
    emit(ctx, payload)


@run_group.group("chaos")
def chaos_group() -> None:
    """混沌工程故障注入。"""


@chaos_group.command("list")
@project_option
@click.pass_context
def chaos_list(ctx: click.Context, project_id: int | None) -> None:
    pid = resolve_pid(ctx, project_id)
    payload = call(ctx, "GET", f"/api/projects/{pid}/chaos-runs")
    if json_mode(ctx):
        return emit(ctx, payload)
    rows = [r for r in pick(payload, "runs") if isinstance(r, dict)]
    if not rows:
        click.echo("（没有混沌运行）")
        return
    click.echo(
        table(
            ["ID", "名称", "故障", "目标", "状态"],
            [[r.get("id"), r.get("name"), r.get("toxic_type"), r.get("target_url"), r.get("status")] for r in rows],
            max_width=44,
        )
    )


@chaos_group.command("create")
@project_option
@click.option("--target-url", required=True, help="被测 URL")
@click.option(
    "--toxic",
    "toxic_type",
    type=click.Choice(["latency", "bandwidth", "timeout", "slicer"]),
    default="latency",
    show_default=True,
)
@click.option("--name", default="", help="运行名称")
@click.option("--params", "params_raw", default=None, help="故障参数 JSON 或 @file.json")
@click.option("--data", "raw", default=None, help="其它 JSON 参数或 @file.json")
@click.pass_context
def chaos_create(
    ctx: click.Context,
    project_id: int | None,
    target_url: str,
    toxic_type: str,
    name: str,
    params_raw: str | None,
    raw: str | None,
) -> None:
    pid = resolve_pid(ctx, project_id)
    data = {
        **load_json_object(raw),
        "name": name,
        "target_url": target_url,
        "toxic_type": toxic_type,
        "params": load_json_object(params_raw, label="params"),
    }
    payload = call(ctx, "POST", f"/api/projects/{pid}/chaos-runs", data=data)
    print_success(ctx, payload, f"混沌演练完成：{payload.get('status')}（{payload.get('note', '')}）")


@run_group.group("fuzz")
def fuzz_group() -> None:
    """接口属性化 Fuzz（Schemathesis）。"""


@fuzz_group.command("list")
@project_option
@click.pass_context
def fuzz_list(ctx: click.Context, project_id: int | None) -> None:
    pid = resolve_pid(ctx, project_id)
    payload = call(ctx, "GET", f"/api/projects/{pid}/api-fuzz")
    if json_mode(ctx):
        return emit(ctx, payload)
    rows = [r for r in pick(payload, "runs") if isinstance(r, dict)]
    if not rows:
        click.echo("（没有 Fuzz 运行）")
        return
    click.echo(
        table(
            ["ID", "目标", "样例数", "状态", "失败"],
            [
                [r.get("id"), r.get("base_url"), r.get("max_examples"), r.get("status"), len(r.get("failures") or [])]
                for r in rows
            ],
            max_width=44,
        )
    )


@fuzz_group.command("create")
@project_option
@click.option("--base-url", required=True, help="被测服务地址")
@click.option("--max-examples", type=int, default=30, show_default=True)
@click.pass_context
def fuzz_create(ctx: click.Context, project_id: int | None, base_url: str, max_examples: int) -> None:
    pid = resolve_pid(ctx, project_id)
    payload = call(
        ctx,
        "POST",
        f"/api/projects/{pid}/api-fuzz",
        data={"base_url": base_url, "max_examples": max_examples},
    )
    print_success(
        ctx,
        payload,
        f"Fuzz 完成：{payload.get('status')}，失败 {len(payload.get('failures') or [])} 项",
    )


@fuzz_group.command("cancel")
@project_option
@click.argument("run_id", type=int)
@click.pass_context
def fuzz_cancel(ctx: click.Context, project_id: int | None, run_id: int) -> None:
    pid = resolve_pid(ctx, project_id)
    payload = call(ctx, "POST", f"/api/projects/{pid}/api-fuzz/{run_id}/cancel", data={})
    print_success(ctx, payload, f"Fuzz #{run_id} 已取消")


@run_group.group("coverage")
def coverage_group() -> None:
    """未覆盖需求补齐用例任务。"""


@coverage_group.command("list")
@project_option
@click.pass_context
def coverage_list(ctx: click.Context, project_id: int | None) -> None:
    pid = resolve_pid(ctx, project_id)
    payload = call(ctx, "GET", f"/api/projects/{pid}/coverage-jobs")
    if json_mode(ctx):
        return emit(ctx, payload)
    rows = [r for r in pick(payload, "jobs") if isinstance(r, dict)]
    if not rows:
        click.echo("（没有补全任务）")
        return
    click.echo(
        table(
            ["ID", "模式", "状态", "已处理", "新增用例"],
            [[r.get("id"), r.get("mode"), r.get("status"), r.get("processed"), r.get("created_cases")] for r in rows],
        )
    )


@coverage_group.command("create")
@project_option
@click.option("--mode", type=click.Choice(["rule", "llm"]), default="rule", show_default=True)
@click.option("--per-requirement", type=int, default=1, show_default=True)
@click.option("--ai-limit", type=int, default=0, show_default=True)
@click.option("--include-covered", is_flag=True, help="连已覆盖需求也补")
@click.pass_context
def coverage_create(
    ctx: click.Context,
    project_id: int | None,
    mode: str,
    per_requirement: int,
    ai_limit: int,
    include_covered: bool,
) -> None:
    pid = resolve_pid(ctx, project_id)
    payload = call(
        ctx,
        "POST",
        f"/api/projects/{pid}/coverage-jobs",
        data={
            "mode": mode,
            "per_requirement": per_requirement,
            "ai_limit": ai_limit,
            "only_uncovered": not include_covered,
        },
    )
    print_success(ctx, payload, f"补全任务已创建：#{payload.get('id')}，状态 {payload.get('status')}")


@coverage_group.command("get")
@click.argument("job_id", type=int)
@click.pass_context
def coverage_get(ctx: click.Context, job_id: int) -> None:
    payload = call(ctx, "GET", f"/api/coverage-jobs/{job_id}")
    emit(ctx, payload)


@coverage_group.command("cancel")
@click.argument("job_id", type=int)
@click.pass_context
def coverage_cancel(ctx: click.Context, job_id: int) -> None:
    payload = call(ctx, "POST", f"/api/coverage-jobs/{job_id}/cancel", data={})
    print_success(ctx, payload, f"补全任务 #{job_id} 已取消")


@run_group.group("explore")
def explore_group() -> None:
    """探索式测试：场景规划与执行。"""


@explore_group.command("plan")
@project_option
@click.option("--api-id", type=int, default=None, help="目标接口 ID")
@click.option("--case-id", type=int, default=None, help="目标用例 ID")
@click.option("--strategy", type=click.Choice(["mixed", "mutation", "missing", "pairwise"]), default="mixed")
@click.option("--max-cases", type=int, default=40, show_default=True)
@click.pass_context
def explore_plan(
    ctx: click.Context,
    project_id: int | None,
    api_id: int | None,
    case_id: int | None,
    strategy: str,
    max_cases: int,
) -> None:
    pid = resolve_pid(ctx, project_id)
    payload = call(
        ctx,
        "POST",
        f"/api/projects/{pid}/exploratory/plan",
        data={"api_id": api_id, "case_id": case_id, "strategy": strategy, "max_cases": max_cases},
    )
    emit(ctx, payload)


@explore_group.command("run")
@project_option
@click.option("--base-url", required=True, help="真实被测地址")
@click.option("--api-id", type=int, default=None)
@click.option("--case-id", type=int, default=None)
@click.option("--strategy", type=click.Choice(["mixed", "mutation", "missing", "pairwise"]), default="mixed")
@click.option("--max-cases", type=int, default=40, show_default=True)
@click.pass_context
def explore_run(
    ctx: click.Context,
    project_id: int | None,
    base_url: str,
    api_id: int | None,
    case_id: int | None,
    strategy: str,
    max_cases: int,
) -> None:
    pid = resolve_pid(ctx, project_id)
    payload = call(
        ctx,
        "POST",
        f"/api/projects/{pid}/exploratory/run",
        data={
            "base_url": base_url,
            "api_id": api_id,
            "case_id": case_id,
            "strategy": strategy,
            "max_cases": max_cases,
        },
    )
    emit(ctx, payload)


@explore_group.command("list")
@project_option
@click.pass_context
def explore_list(ctx: click.Context, project_id: int | None) -> None:
    pid = resolve_pid(ctx, project_id)
    payload = call(ctx, "GET", f"/api/projects/{pid}/exploratory/run")
    if json_mode(ctx):
        return emit(ctx, payload)
    rows = [r for r in pick(payload, "runs") if isinstance(r, dict)]
    if not rows:
        click.echo("（没有探索式运行）")
        return
    click.echo(
        table(
            ["ID", "目标", "策略", "状态", "场景数"],
            [[r.get("id"), r.get("target"), r.get("strategy"), r.get("status"), r.get("scenario_count")] for r in rows],
            max_width=44,
        )
    )


@explore_group.command("get")
@click.argument("run_id", type=int)
@click.pass_context
def explore_get(ctx: click.Context, run_id: int) -> None:
    payload = call(ctx, "GET", f"/api/exploratory-runs/{run_id}")
    emit(ctx, payload)
