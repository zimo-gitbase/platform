"""Quality insight commands: traceability, gates, risk and benchmarks."""

from __future__ import annotations

import click

from ..core.output import emit, json_mode, kv_table, pick, table
from ..core.parsing import load_json_object
from .common import call, project_id as resolve_pid, project_option


@click.group("quality")
def quality_group() -> None:
    """质量度量：追溯矩阵、门禁、风险、验收与效果。"""


@quality_group.command("matrix")
@project_option
@click.option("--full", is_flag=True, help="显示关联用例数量为 0 的需求")
@click.pass_context
def quality_matrix(ctx: click.Context, project_id: int | None, full: bool) -> None:
    """需求 → 用例 → 缺陷 追溯矩阵。"""
    pid = resolve_pid(ctx, project_id)
    payload = call(ctx, "GET", f"/api/projects/{pid}/traceability")
    if json_mode(ctx):
        return emit(ctx, payload)
    rows = [r for r in pick(payload, "rows") if isinstance(r, dict)]
    if not full:
        rows = [r for r in rows if r.get("testcase_count")]
    click.echo(f"项目 #{pid} · {len(rows)} 条需求（{'全部' if full else '仅已覆盖'}）")
    click.echo(
        table(
            ["需求", "标题", "用例", "缺陷"],
            [
                [
                    (r.get("requirement") or {}).get("code"),
                    (r.get("requirement") or {}).get("title"),
                    r.get("testcase_count", 0),
                    r.get("defect_count", 0),
                ]
                for r in rows
            ],
            max_width=54,
        )
    )


@quality_group.command("gate")
@project_option
@click.option("--min-coverage", type=float, default=0.8, show_default=True)
@click.pass_context
def quality_gate(ctx: click.Context, project_id: int | None, min_coverage: float) -> None:
    """发布门禁判定。"""
    pid = resolve_pid(ctx, project_id)
    payload = call(
        ctx, "GET", f"/api/projects/{pid}/gate", params={"min_coverage": min_coverage}
    )
    if json_mode(ctx):
        return emit(ctx, payload)
    passed = bool(payload.get("passed"))
    click.echo(
        (click.style("✓ 门禁通过", fg="green", bold=True) if passed else click.style("✗ 门禁拦截", fg="red", bold=True))
        + f" · 结论 {payload.get('verdict')}"
    )
    coverage = payload.get("coverage") or {}
    click.echo(f"需求覆盖率 {float(coverage.get('rate') or 0) * 100:.1f}%（门槛 {float(coverage.get('min') or 0) * 100:.1f}%）")
    blockers = payload.get("blockers") or []
    warnings = payload.get("warnings") or []
    if blockers:
        click.echo("\n阻塞项：")
        for item in blockers:
            click.echo(f"  ✗ {item}")
    if warnings:
        click.echo("\n警告：")
        for item in warnings:
            click.echo(f"  ⚠ {item}")


@quality_group.command("risk")
@project_option
@click.option("--limit", type=int, default=30, show_default=True)
@click.pass_context
def quality_risk(ctx: click.Context, project_id: int | None, limit: int) -> None:
    """需求风险排行。"""
    pid = resolve_pid(ctx, project_id)
    payload = call(
        ctx, "GET", f"/api/projects/{pid}/risk-ranking", params={"limit": limit}
    )
    if json_mode(ctx):
        return emit(ctx, payload)
    rows = [r for r in pick(payload, "rows") if isinstance(r, dict)]
    if not rows:
        click.echo("（没有风险数据）")
        return
    click.echo(
        table(
            ["需求", "分数", "用例", "缺陷", "理由"],
            [
                [
                    (r.get("requirement") or {}).get("code"),
                    r.get("score"),
                    r.get("cases"),
                    r.get("defects"),
                    "；".join(r.get("reasons") or []),
                ]
                for r in rows
            ],
            max_width=52,
        )
    )


@quality_group.command("release")
@project_option
@click.option("--data", "raw", default=None, help="发起验收决策的 JSON 或 @file.json；不传则读取最近结果")
@click.pass_context
def quality_release(ctx: click.Context, project_id: int | None, raw: str | None) -> None:
    """发布验收决策（不传 --data 时读取最近一次）。"""
    pid = resolve_pid(ctx, project_id)
    if raw:
        payload = call(
            ctx,
            "POST",
            f"/api/projects/{pid}/release-decision",
            data=load_json_object(raw),
        )
    else:
        payload = call(ctx, "GET", f"/api/projects/{pid}/release-decision")
    if json_mode(ctx):
        return emit(ctx, payload)
    click.echo(
        kv_table(
            [
                ("结论", payload.get("verdict") or payload.get("decision") or "—"),
                ("是否可发布", "是" if payload.get("release_ok", payload.get("passed")) else "否"),
                ("摘要", payload.get("summary") or payload.get("reason") or "—"),
            ]
        )
    )


@quality_group.command("capability")
@project_option
@click.pass_context
def quality_capability(ctx: click.Context, project_id: int | None) -> None:
    """能力自评：知识资产、用例、执行等覆盖情况。"""
    pid = resolve_pid(ctx, project_id)
    payload = call(ctx, "GET", f"/api/projects/{pid}/capability-audit")
    if json_mode(ctx):
        return emit(ctx, payload)
    rows = [r for r in pick(payload, "rows") if isinstance(r, dict)]
    if not rows:
        click.echo("（没有能力数据）")
        return
    click.echo(
        table(
            ["领域", "能力", "状态", "说明", "下一步"],
            [
                [r.get("area"), r.get("name"), r.get("status_label"), r.get("detail"), r.get("next_action")]
                for r in rows
            ],
            max_width=46,
        )
    )


@quality_group.command("effectiveness")
@project_option
@click.pass_context
def quality_effectiveness(ctx: click.Context, project_id: int | None) -> None:
    """缺陷检出代理指标。"""
    pid = resolve_pid(ctx, project_id)
    payload = call(ctx, "GET", f"/api/projects/{pid}/effectiveness")
    if json_mode(ctx):
        return emit(ctx, payload)
    summary = payload.get("summary") or {}
    click.echo(
        kv_table(
            [
                ("缺陷总数", summary.get("total")),
                ("关联用例", summary.get("with_case")),
                ("有断言", summary.get("assertion_backed")),
                ("已执行", summary.get("executed")),
                ("关联率", f"{summary.get('link_rate', 0)}%"),
            ]
        )
    )
    if payload.get("definition"):
        click.echo("\n" + str(payload["definition"]))


@quality_group.command("benchmark")
@project_option
@click.pass_context
def quality_benchmark(ctx: click.Context, project_id: int | None) -> None:
    """基准与归因评测结果。"""
    pid = resolve_pid(ctx, project_id)
    payload = call(ctx, "GET", f"/api/projects/{pid}/benchmarks")
    if json_mode(ctx):
        return emit(ctx, payload)
    rows = [r for r in pick(payload, "runs") if isinstance(r, dict)]
    if not rows:
        click.echo("（没有基准结果）")
        return
    click.echo(
        table(
            ["ID", "类型", "样本", "正确", "误报", "漏报"],
            [[r.get("id"), r.get("kind"), r.get("total"), r.get("correct"), r.get("false_positive"), r.get("false_negative")] for r in rows],
        )
    )


@quality_group.command("trend")
@project_option
@click.pass_context
def quality_trend(ctx: click.Context, project_id: int | None) -> None:
    """质量趋势。"""
    pid = resolve_pid(ctx, project_id)
    payload = call(ctx, "GET", f"/api/projects/{pid}/trend")
    emit(ctx, payload)


@quality_group.command("drift")
@project_option
@click.pass_context
def quality_drift(ctx: click.Context, project_id: int | None) -> None:
    """需求/用例漂移检测。"""
    pid = resolve_pid(ctx, project_id)
    payload = call(ctx, "GET", f"/api/projects/{pid}/drift")
    emit(ctx, payload)


@quality_group.command("standard-report")
@project_option
@click.pass_context
def quality_standard_report(ctx: click.Context, project_id: int | None) -> None:
    """标准测试报告数据。"""
    pid = resolve_pid(ctx, project_id)
    payload = call(ctx, "GET", f"/api/projects/{pid}/standard-report")
    emit(ctx, payload)


@quality_group.group("reproductions")
def reproductions_group() -> None:
    """缺陷复现用例。"""


@reproductions_group.command("list")
@project_option
@click.pass_context
def reproductions_list(ctx: click.Context, project_id: int | None) -> None:
    pid = resolve_pid(ctx, project_id)
    payload = call(ctx, "GET", f"/api/projects/{pid}/reproductions")
    if json_mode(ctx):
        return emit(ctx, payload)
    rows = [r for r in pick(payload, "cases") if isinstance(r, dict)]
    if not rows:
        click.echo("（没有复现用例）")
        return
    click.echo(
        table(
            ["ID", "名称", "状态", "关联缺陷"],
            [[r.get("id"), r.get("name"), r.get("status"), r.get("defect_code") or "—"] for r in rows],
            max_width=50,
        )
    )


@reproductions_group.command("seed")
@project_option
@click.option("--defect", "defect_codes", multiple=True, help="只用这些缺陷编号，可重复")
@click.pass_context
def reproductions_seed(
    ctx: click.Context, project_id: int | None, defect_codes: tuple[str, ...]
) -> None:
    """从缺陷批量生成复现用例。"""
    pid = resolve_pid(ctx, project_id)
    payload = call(
        ctx,
        "POST",
        f"/api/projects/{pid}/reproductions",
        data={"seed_from_defects": True, "defect_codes": list(defect_codes)},
    )
    emit(ctx, payload)


@reproductions_group.command("run")
@click.argument("reproduction_id", type=int)
@click.option("--base-url", default="", help="被测服务地址")
@click.pass_context
def reproductions_run(ctx: click.Context, reproduction_id: int, base_url: str) -> None:
    """执行一条复现用例。"""
    payload = call(
        ctx,
        "POST",
        f"/api/reproductions/{reproduction_id}/run",
        data={"base_url": base_url} if base_url else {},
    )
    emit(ctx, payload)
