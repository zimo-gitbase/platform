"""Tests assets: requirements, test cases and defects."""

from __future__ import annotations

from typing import Any

import click

from ..core.client import PlatformError
from ..core.output import emit, json_mode, pick, table
from ..core.parsing import load_json_object, load_json_value
from .common import (
    call,
    client_of,
    fetch_paged,
    print_success,
    project_id as resolve_pid,
    project_option,
    show_detail,
)


def _post_file(
    ctx: click.Context,
    path: str,
    fields: dict[str, Any],
    file_field: str,
    file_path: str,
) -> Any:
    try:
        return client_of(ctx).request(
            "POST", path, data=fields, files={file_field: file_path}
        )
    except PlatformError as exc:
        raise click.ClickException(str(exc)) from exc


# ---------------------------------------------------------------------------
# requirement
# ---------------------------------------------------------------------------


@click.group("requirement")
def requirement_group() -> None:
    """需求：导入、升版、生成用例。"""


@requirement_group.command("list")
@project_option
@click.option("--limit", type=int, default=20, show_default=True)
@click.option("--offset", type=int, default=0, show_default=True)
@click.option("--all", "all_rows", is_flag=True, help="显示全部")
@click.pass_context
def requirement_list(
    ctx: click.Context, project_id: int | None, limit: int, offset: int, all_rows: bool
) -> None:
    """列出需求。"""
    pid = resolve_pid(ctx, project_id)
    payload = call(ctx, "GET", f"/api/projects/{pid}/requirements/")
    rows = [r for r in pick(payload, "requirements") if isinstance(r, dict)]
    total = len(rows)
    window = rows if all_rows else rows[offset : offset + limit]
    if json_mode(ctx):
        return emit(ctx, {"requirements": window, "total": total, "offset": offset, "limit": limit})
    click.echo(f"项目 #{pid} · 共 {total} 条需求")
    if window:
        click.echo(
            table(
                ["编号", "标题", "版本", "状态"],
                [
                    [r.get("code"), r.get("title"), f"v{r.get('current_version', 1)}", r.get("status")]
                    for r in window
                ],
                max_width=58,
            )
        )
    else:
        click.echo("（无数据）")


@requirement_group.command("get")
@click.argument("requirement_id", type=int)
@click.pass_context
def requirement_get(ctx: click.Context, requirement_id: int) -> None:
    """查看需求详情及其关联用例/缺陷。"""
    payload = call(ctx, "GET", f"/api/requirements/{requirement_id}/")
    if json_mode(ctx):
        return emit(ctx, payload)
    versions = payload.get("versions") or []
    testcases = payload.get("testcases") or []
    defects = payload.get("defects") or []
    show_detail(
        ctx,
        payload,
        title=f"{payload.get('code')} · {payload.get('title')}",
        fields=[
            ("项目", payload.get("project_id")),
            ("版本", f"v{payload.get('current_version')}"),
            ("状态", payload.get("status")),
            ("关联用例", len(testcases)),
            ("关联缺陷", len(defects)),
        ],
        sections=[
            (
                "版本历史",
                ["版本", "来源", "变更说明"],
                [[f"v{v.get('version_no')}", v.get("source"), v.get("change_note")] for v in versions],
            ),
            (
                "关联用例",
                ["编号", "标题", "类型", "状态"],
                [[c.get("code"), c.get("title"), c.get("kind"), c.get("status")] for c in testcases],
            ),
            (
                "关联缺陷",
                ["编号", "标题", "严重度", "状态"],
                [[d.get("code"), d.get("title"), d.get("severity"), d.get("status")] for d in defects],
            ),
        ],
    )


@requirement_group.command("create")
@project_option
@click.option("--title", required=True, help="需求标题")
@click.option("--content", default=None, help="需求正文（默认同标题）")
@click.option("--acceptance", default="", help="验收标准")
@click.pass_context
def requirement_create(
    ctx: click.Context, project_id: int | None, title: str, content: str | None, acceptance: str
) -> None:
    """新建一条需求。"""
    pid = resolve_pid(ctx, project_id)
    payload = call(
        ctx,
        "POST",
        f"/api/projects/{pid}/requirements/",
        data={"title": title, "content": content or title, "acceptance_criteria": acceptance},
    )
    print_success(
        ctx, payload, f"需求已创建：{payload.get('code')}（v{payload.get('version')}）"
    )


@requirement_group.command("import")
@project_option
@click.option("--title", default="需求文档", show_default=True)
@click.option("--content", default=None, help="需求全文")
@click.option("--file", "file_path", type=click.Path(exists=True, dir_okay=False), default=None,
              help="上传 .md/.txt/.docx/.pdf 文件")
@click.pass_context
def requirement_import(
    ctx: click.Context,
    project_id: int | None,
    title: str,
    content: str | None,
    file_path: str | None,
) -> None:
    """导入需求文档（文本或多段文件）。"""
    pid = resolve_pid(ctx, project_id)
    if file_path:
        payload = _post_file(
            ctx,
            f"/api/projects/{pid}/requirements/import",
            {"title": title},
            "file",
            file_path,
        )
    else:
        if not content:
            raise click.ClickException("需要 --content 或 --file")
        payload = call(
            ctx,
            "POST",
            f"/api/projects/{pid}/requirements/import",
            data={"title": title, "content": content},
        )
    created = payload.get("created") or []
    print_success(ctx, payload, f"导入完成，新增 {len(created)} 条需求")


@requirement_group.command("upgrade")
@click.argument("requirement_id", type=int)
@click.option("--content", required=True, help="新版本需求全文")
@click.option("--note", default="", help="变更说明")
@click.option("--no-regenerate", is_flag=True, help="不自动重生成关联用例")
@click.option("--llm", is_flag=True, help="允许使用大模型重生成")
@click.pass_context
def requirement_upgrade(
    ctx: click.Context,
    requirement_id: int,
    content: str,
    note: str,
    no_regenerate: bool,
    llm: bool,
) -> None:
    """升级需求版本（可选自动重生成用例）。"""
    payload = call(
        ctx,
        "POST",
        f"/api/requirements/{requirement_id}/upgrade",
        data={
            "content": content,
            "change_note": note,
            "auto_regen": not no_regenerate,
            "use_llm": llm,
        },
    )
    print_success(ctx, payload, f"需求已升级到 v{payload.get('version')}")


@requirement_group.command("regenerate")
@click.argument("requirement_id", type=int)
@click.option("--no-llm", is_flag=True, help="只用规则版，不调用大模型")
@click.pass_context
def requirement_regenerate(ctx: click.Context, requirement_id: int, no_llm: bool) -> None:
    """按需求变更差异重生成关联用例。"""
    payload = call(
        ctx,
        "POST",
        f"/api/requirements/{requirement_id}/regenerate",
        data={"use_llm": not no_llm},
    )
    print_success(ctx, payload, "用例重生成完成")


@requirement_group.command("generate-cases")
@click.argument("requirement_id", type=int)
@click.option("--kind", "kinds", multiple=True, help="限定用例类型，可重复（api/ui/app）")
@click.pass_context
def requirement_generate_cases(ctx: click.Context, requirement_id: int, kinds: tuple[str, ...]) -> None:
    """按需求一键生成用例。"""
    data: dict[str, Any] = {}
    if kinds:
        data["kinds"] = list(kinds)
    payload = call(ctx, "POST", f"/api/requirements/{requirement_id}/generate-cases", data=data)
    created = payload.get("created") or []
    print_success(ctx, payload, f"已生成 {len(created)} 条用例")


@requirement_group.command("ai-cases")
@click.argument("requirement_id", type=int)
@click.option("--data", "raw", default=None, help="额外 JSON 参数或 @file.json")
@click.pass_context
def requirement_ai_cases(ctx: click.Context, requirement_id: int, raw: str | None) -> None:
    """用 AI 生成用例建议（不落库）。"""
    payload = call(
        ctx,
        "POST",
        f"/api/requirements/{requirement_id}/ai-cases",
        data=load_json_object(raw),
    )
    emit(ctx, payload)


# ---------------------------------------------------------------------------
# testcase
# ---------------------------------------------------------------------------


@click.group("testcase")
def testcase_group() -> None:
    """测试用例：创建、评审、执行、生成代码与断言。"""


@testcase_group.command("list")
@project_option
@click.option("--limit", type=int, default=20, show_default=True)
@click.option("--offset", type=int, default=0, show_default=True)
@click.option("--kind", default=None, help="按类型过滤：api/ui/app")
@click.option("--status", default=None, help="按状态过滤")
@click.option("--all", "all_rows", is_flag=True, help="遍历全部分页")
@click.pass_context
def testcase_list(
    ctx: click.Context,
    project_id: int | None,
    limit: int,
    offset: int,
    kind: str | None,
    status: str | None,
    all_rows: bool,
) -> None:
    """列出测试用例。"""
    pid = resolve_pid(ctx, project_id)
    rows = fetch_paged(
        ctx,
        f"/api/projects/{pid}/testcases/",
        "testcases",
        limit=limit,
        offset=offset,
        all_rows=all_rows,
    )
    if kind:
        rows = [r for r in rows if r.get("kind") == kind]
    if status:
        rows = [r for r in rows if r.get("status") == status]
    if json_mode(ctx):
        return emit(ctx, {"testcases": rows, "count": len(rows)})
    click.echo(f"项目 #{pid} · 显示 {len(rows)} 条用例")
    if rows:
        click.echo(
            table(
                ["编号", "标题", "类型", "版本", "状态"],
                [
                    [
                        r.get("code"),
                        r.get("title"),
                        r.get("kind"),
                        f"v{r.get('current_version', 1)}",
                        r.get("status"),
                    ]
                    for r in rows
                ],
                max_width=58,
            )
        )
    else:
        click.echo("（无数据）")


@testcase_group.command("get")
@click.argument("testcase_id", type=int)
@click.pass_context
def testcase_get(ctx: click.Context, testcase_id: int) -> None:
    """查看用例详情、步骤与关联需求。"""
    payload = call(ctx, "GET", f"/api/testcases/{testcase_id}/")
    if json_mode(ctx):
        return emit(ctx, payload)
    steps = payload.get("steps") or []
    requirements = payload.get("requirements") or []
    show_detail(
        ctx,
        payload,
        title=f"{payload.get('code')} · {payload.get('title')}",
        fields=[
            ("项目", payload.get("project_id")),
            ("类型 / 优先级", f"{payload.get('kind')} / {payload.get('priority')}"),
            ("状态", payload.get("status")),
            ("版本", f"v{payload.get('current_version')}"),
            ("前置条件", payload.get("preconditions") or "—"),
            ("关联需求", "，".join(r.get("code", "") for r in requirements) or "—"),
        ],
        sections=[
            (
                "步骤",
                ["#", "操作", "预期"],
                [[i + 1, s.get("action"), s.get("expected")] for i, s in enumerate(steps)],
            ),
        ],
    )


@testcase_group.command("create")
@project_option
@click.option("--title", required=True)
@click.option("--kind", type=click.Choice(["api", "ui", "app"]), default="api", show_default=True)
@click.option("--requirement", "requirement_id", type=int, default=None, help="关联需求 ID")
@click.option("--preconditions", default="", help="前置条件")
@click.option("--steps", default=None, help="步骤 JSON 数组或 @file.json")
@click.pass_context
def testcase_create(
    ctx: click.Context,
    project_id: int | None,
    title: str,
    kind: str,
    requirement_id: int | None,
    preconditions: str,
    steps: str | None,
) -> None:
    """新建测试用例。"""
    pid = resolve_pid(ctx, project_id)
    parsed_steps = load_json_value(steps, label="steps") or []
    if not isinstance(parsed_steps, list):
        raise click.ClickException("steps 必须是 JSON 数组")
    payload = call(
        ctx,
        "POST",
        f"/api/projects/{pid}/testcases/",
        data={
            "title": title,
            "kind": kind,
            "requirement_id": requirement_id,
            "preconditions": preconditions,
            "steps": parsed_steps,
        },
    )
    print_success(
        ctx, payload, f"用例已创建：{payload.get('code')}（v{payload.get('version')}）"
    )


@testcase_group.command("run")
@click.argument("testcase_id", type=int)
@click.option("--base-url", default="", help="被测服务地址")
@click.pass_context
def testcase_run(ctx: click.Context, testcase_id: int, base_url: str) -> None:
    """执行一条用例（失败会自动建缺陷）。"""
    payload = call(
        ctx,
        "POST",
        f"/api/testcases/{testcase_id}/run",
        data={"base_url": base_url},
    )
    if json_mode(ctx):
        return emit(ctx, payload)
    click.echo(
        f"执行完成：{payload.get('status')}"
        f" · result #{payload.get('result_id')}"
        f" · engine {payload.get('engine', '—')}"
    )
    defect = payload.get("defect") or {}
    if defect.get("code"):
        click.echo(f"自动建缺陷：{defect['code']}（{'新建' if defect.get('created') else '已存在'}）")
    if payload.get("flaky_note"):
        click.echo(payload["flaky_note"])
    if payload.get("environment_note"):
        click.echo(payload["environment_note"])


@testcase_group.command("run-concurrent")
@click.argument("testcase_id", type=int)
@click.option("--base-url", default="", help="被测服务地址")
@click.option("--n", type=int, default=5, show_default=True, help="并发次数")
@click.pass_context
def testcase_run_concurrent(ctx: click.Context, testcase_id: int, base_url: str, n: int) -> None:
    """并发执行同一条用例，观察稳定性。"""
    payload = call(
        ctx,
        "POST",
        f"/api/testcases/{testcase_id}/run-concurrent",
        data={"base_url": base_url, "n": n},
    )
    emit(ctx, payload)


@testcase_group.command("run-platform")
@click.argument("testcase_id", type=int)
@click.option("--data", "raw", default=None, help="执行参数 JSON 或 @file.json")
@click.pass_context
def testcase_run_platform(ctx: click.Context, testcase_id: int, raw: str | None) -> None:
    """通过平台执行器执行 UI/App 用例。"""
    payload = call(
        ctx,
        "POST",
        f"/api/testcases/{testcase_id}/run-platform",
        data=load_json_object(raw),
    )
    emit(ctx, payload)


@testcase_group.command("review")
@click.argument("testcase_id", type=int)
@click.option(
    "--action",
    type=click.Choice(["approve", "reject", "needs_review"]),
    required=True,
)
@click.option("--note", default="", help="评审备注")
@click.pass_context
def testcase_review(ctx: click.Context, testcase_id: int, action: str, note: str) -> None:
    """评审用例：通过 / 驳回 / 待评审。"""
    payload = call(
        ctx,
        "POST",
        f"/api/testcases/{testcase_id}/review",
        data={"action": action, "note": note},
    )
    print_success(ctx, payload, f"评审完成：{payload.get('status')}")


@testcase_group.command("generate-code")
@click.argument("testcase_id", type=int)
@click.option("--data", "raw", default=None, help="生成参数 JSON 或 @file.json")
@click.pass_context
def testcase_generate_code(ctx: click.Context, testcase_id: int, raw: str | None) -> None:
    """为用例生成可执行代码。"""
    payload = call(
        ctx,
        "POST",
        f"/api/testcases/{testcase_id}/generate-code",
        data=load_json_object(raw),
    )
    emit(ctx, payload)


@testcase_group.group("assertions")
def assertions_group() -> None:
    """自动断言：生成、应用、执行。"""


@assertions_group.command("generate")
@project_option
@click.option("--data", "raw", default=None, help="生成参数 JSON 或 @file.json")
@click.pass_context
def assertions_generate(ctx: click.Context, project_id: int | None, raw: str | None) -> None:
    """为项目生成断言建议。"""
    pid = resolve_pid(ctx, project_id)
    payload = call(
        ctx,
        "POST",
        f"/api/projects/{pid}/assertions/generate",
        data=load_json_object(raw),
    )
    emit(ctx, payload)


@assertions_group.command("apply")
@click.argument("testcase_id", type=int)
@click.option("--data", "raw", required=True, help='{"assertions": [...]} 或 @file.json')
@click.pass_context
def assertions_apply(ctx: click.Context, testcase_id: int, raw: str) -> None:
    """把断言写入指定用例。"""
    payload = call(
        ctx,
        "POST",
        f"/api/testcases/{testcase_id}/assertions/apply",
        data=load_json_object(raw),
    )
    print_success(ctx, payload, "断言已应用")


@assertions_group.command("run")
@click.argument("testcase_id", type=int)
@click.pass_context
def assertions_run(ctx: click.Context, testcase_id: int) -> None:
    """执行用例的断言。"""
    payload = call(ctx, "POST", f"/api/testcases/{testcase_id}/assertions/run", data={})
    emit(ctx, payload)


# ---------------------------------------------------------------------------
# defect
# ---------------------------------------------------------------------------


@click.group("defect")
def defect_group() -> None:
    """缺陷：列表、指派、状态流转、AI 分诊。"""


@defect_group.command("list")
@project_option
@click.option("--limit", type=int, default=20, show_default=True)
@click.option("--offset", type=int, default=0, show_default=True)
@click.option("--status", default=None, help="按状态过滤")
@click.option("--severity", default=None, help="按严重度过滤")
@click.option("--all", "all_rows", is_flag=True, help="遍历全部分页")
@click.pass_context
def defect_list(
    ctx: click.Context,
    project_id: int | None,
    limit: int,
    offset: int,
    status: str | None,
    severity: str | None,
    all_rows: bool,
) -> None:
    """列出项目缺陷。"""
    pid = resolve_pid(ctx, project_id)
    rows = fetch_paged(
        ctx,
        f"/api/projects/{pid}/defects/",
        "defects",
        limit=limit,
        offset=offset,
        all_rows=all_rows,
    )
    if status:
        rows = [r for r in rows if r.get("status") == status]
    if severity:
        rows = [r for r in rows if r.get("severity") == severity]
    if json_mode(ctx):
        return emit(ctx, {"defects": rows, "count": len(rows)})
    click.echo(f"项目 #{pid} · 显示 {len(rows)} 条缺陷")
    if rows:
        click.echo(
            table(
                ["编号", "标题", "严重度", "状态", "指派用户"],
                [
                    [r.get("code"), r.get("title"), r.get("severity"), r.get("status"), r.get("assignee_id") or "—"]
                    for r in rows
                ],
                max_width=58,
            )
        )
    else:
        click.echo("（无数据）")


@defect_group.command("get")
@click.argument("defect_id", type=int)
@click.pass_context
def defect_get(ctx: click.Context, defect_id: int) -> None:
    """查看缺陷详情与修复建议。"""
    payload = call(ctx, "GET", f"/api/defects/{defect_id}/")
    if json_mode(ctx):
        return emit(ctx, payload)
    suggestion = payload.get("fix_suggestion") or {}
    triage = payload.get("ai_triage") or {}
    show_detail(
        ctx,
        payload,
        title=f"{payload.get('code')} · {payload.get('title')}",
        fields=[
            ("项目", payload.get("project_id")),
            ("严重度 / 状态", f"{payload.get('severity')} / {payload.get('status')}"),
            ("版本", f"v{payload.get('current_version')}"),
            ("AI 分诊", f"{triage.get('severity', '—')} / {triage.get('category', '—')}"),
            ("修复建议", suggestion.get("summary") or "—"),
            ("建议来源", payload.get("fix_suggestion_source") or "—"),
        ],
        sections=[
            (
                "关联用例",
                ["编号", "标题"],
                [[c.get("code"), c.get("title")] for c in payload.get("testcases") or []],
            ),
            (
                "关联需求",
                ["编号", "标题"],
                [[r.get("code"), r.get("title")] for r in payload.get("requirements") or []],
            ),
        ],
    )


@defect_group.command("status")
@click.argument("defect_id", type=int)
@click.option(
    "--status",
    required=True,
    help="目标状态：new/open/triaged/in_progress/fixed/verified/closed/rejected",
)
@click.option("--note", default="", help="变更说明")
@click.pass_context
def defect_status(ctx: click.Context, defect_id: int, status: str, note: str) -> None:
    """流转缺陷状态。"""
    payload = call(
        ctx,
        "POST",
        f"/api/defects/{defect_id}/status",
        data={"status": status, "note": note},
    )
    print_success(ctx, payload, f"缺陷状态已改为 {payload.get('status')}")


@defect_group.command("assign")
@click.argument("defect_id", type=int)
@click.option("--assignee", "-a", required=True, help="目标成员用户名")
@click.pass_context
def defect_assign(ctx: click.Context, defect_id: int, assignee: str) -> None:
    """指派缺陷。"""
    payload = call(
        ctx,
        "POST",
        f"/api/defects/{defect_id}/assign",
        data={"assignee": assignee},
    )
    print_success(ctx, payload, f"已指派给 {payload.get('assignee')}")


@defect_group.command("triage")
@click.argument("defect_id", type=int)
@click.option("--data", "raw", default=None, help="额外 JSON 参数或 @file.json")
@click.pass_context
def defect_triage(ctx: click.Context, defect_id: int, raw: str | None) -> None:
    """用 AI 对缺陷做严重度/类别分诊。"""
    payload = call(
        ctx,
        "POST",
        f"/api/defects/{defect_id}/ai-triage",
        data=load_json_object(raw),
    )
    emit(ctx, payload)


@defect_group.command("fix-suggestion")
@click.argument("defect_id", type=int)
@click.pass_context
def defect_fix_suggestion(ctx: click.Context, defect_id: int) -> None:
    """刷新缺陷的修复建议（大模型可用时走大模型）。"""
    payload = call(
        ctx, "POST", f"/api/defects/{defect_id}/fix-suggestion", data={}
    )
    emit(ctx, payload)


@defect_group.command("submit-external")
@click.argument("defect_id", type=int)
@click.pass_context
def defect_submit_external(ctx: click.Context, defect_id: int) -> None:
    """把缺陷提交到外部 BUG 系统（需服务端配置）。"""
    payload = call(ctx, "POST", f"/api/defects/{defect_id}/submit-external", data={})
    print_success(ctx, payload, "已提交到外部缺陷系统")
