"""Test assets: elements, test data, discovery, knowledge and environments."""

from __future__ import annotations

from pathlib import Path

import click

from ..core.output import emit, json_mode, kv_table, pick, table
from ..core.parsing import load_json_object
from .common import (
    call,
    print_success,
    project_id as resolve_pid,
    project_option,
)


@click.group("asset")
def asset_group() -> None:
    """测试资产：元素、测试数据、接口发现、知识库、环境。"""


# ---------------------------------------------------------------------------
# elements
# ---------------------------------------------------------------------------


@asset_group.group("elements")
def elements_group() -> None:
    """UI 元素与页面对象。"""


@elements_group.command("list")
@project_option
@click.option("--show-elements", is_flag=True, help="展开每页元素明细")
@click.pass_context
def elements_list(ctx: click.Context, project_id: int | None, show_elements: bool) -> None:
    pid = resolve_pid(ctx, project_id)
    payload = call(ctx, "GET", f"/api/projects/{pid}/elements/")
    if json_mode(ctx):
        return emit(ctx, payload)
    pages = [p for p in pick(payload, "pages") if isinstance(p, dict)]
    if not pages:
        click.echo("（没有元素资产）")
        return
    click.echo(
        table(
            ["页面 ID", "名称", "URL", "元素数", "截图"],
            [
                [p.get("id"), p.get("name"), p.get("url"), p.get("count"), "有" if p.get("has_shot") else "无"]
                for p in pages
            ],
            max_width=48,
        )
    )
    if show_elements:
        for page in pages:
            elements = page.get("elements") or []
            if not elements:
                continue
            click.echo(f"\n{page.get('name')}（{len(elements)} 个元素）")
            click.echo(
                table(
                    ["名称", "语义", "Locator"],
                    [
                        [
                            e.get("name"),
                            e.get("semantic"),
                            "；".join(
                                f"{loc.get('strategy')}={loc.get('value')}"
                                for loc in (e.get("locators") or [])[:2]
                            ),
                        ]
                        for e in elements
                    ],
                    max_width=44,
                )
            )


@elements_group.command("crawl")
@project_option
@click.option("--start-url", required=True, help="爬取起点 URL")
@click.option("--max-pages", type=int, default=30, show_default=True)
@click.option("--max-depth", type=int, default=3, show_default=True)
@click.option("--username", default="", help="登录用户名")
@click.option("--password", default="", help="登录密码")
@click.option("--timeout", "timeout_seconds", type=int, default=300, show_default=True)
@click.pass_context
def elements_crawl(
    ctx: click.Context,
    project_id: int | None,
    start_url: str,
    max_pages: int,
    max_depth: int,
    username: str,
    password: str,
    timeout_seconds: int,
) -> None:
    """爬取页面并同步元素。"""
    pid = resolve_pid(ctx, project_id)
    payload = call(
        ctx,
        "POST",
        f"/api/projects/{pid}/elements/crawl",
        data={
            "start_url": start_url,
            "max_pages": max_pages,
            "max_depth": max_depth,
            "username": username,
            "password": password,
            "timeout_seconds": timeout_seconds,
        },
    )
    print_success(ctx, payload, f"爬取任务已启动：{payload.get('job_id') or payload.get('id')}")


@elements_group.command("crawl-job")
@project_option
@click.argument("job_id")
@click.pass_context
def elements_crawl_job(ctx: click.Context, project_id: int | None, job_id: str) -> None:
    pid = resolve_pid(ctx, project_id)
    payload = call(ctx, "GET", f"/api/projects/{pid}/elements/crawl/{job_id}")
    emit(ctx, payload)


@elements_group.command("crawl-cancel")
@project_option
@click.argument("job_id")
@click.pass_context
def elements_crawl_cancel(ctx: click.Context, project_id: int | None, job_id: str) -> None:
    pid = resolve_pid(ctx, project_id)
    payload = call(ctx, "POST", f"/api/projects/{pid}/elements/crawl/{job_id}/cancel", data={})
    print_success(ctx, payload, f"爬取任务 {job_id} 已取消")


@elements_group.command("page-object")
@project_option
@click.option("--page", "page_id", type=int, default=None, help="只导出某个页面")
@click.option("--lang", type=click.Choice(["python", "java", "ts"]), default="python", show_default=True)
@click.option("--output", "-o", type=click.Path(dir_okay=False), default=None)
@click.pass_context
def elements_page_object(
    ctx: click.Context, project_id: int | None, page_id: int | None, lang: str, output: str | None
) -> None:
    """导出 Page Object 代码。"""
    pid = resolve_pid(ctx, project_id)
    payload = call(
        ctx,
        "GET",
        f"/api/projects/{pid}/elements/page-object",
        params={"page_id": page_id, "lang": lang},
    )
    if isinstance(payload, dict) and payload.get("code"):
        content = str(payload["code"])
    elif isinstance(payload, dict) and payload.get("page_objects"):
        content = "\n\n".join(
            str(item.get("code") or "") for item in payload["page_objects"] if item.get("code")
        )
    elif isinstance(payload, dict) and payload.get("content"):
        content = str(payload["content"])
    else:
        content = payload if isinstance(payload, str) else str(payload)
    if output:
        path = Path(output).expanduser()
        path.write_text(content, encoding="utf-8")
        print_success(ctx, {"output": str(path)}, f"已写入 {path}")
    else:
        click.echo(content)


@elements_group.group("mobile")
def mobile_group() -> None:
    """移动端元素（Appium XML）。"""


@mobile_group.command("sync")
@project_option
@click.option("--xml", "xml_path", type=click.Path(exists=True, dir_okay=False), required=True)
@click.option("--platform", default="android", show_default=True)
@click.option("--page-name", default="", help="页面名称")
@click.pass_context
def mobile_sync(
    ctx: click.Context, project_id: int | None, xml_path: str, platform: str, page_name: str
) -> None:
    pid = resolve_pid(ctx, project_id)
    xml = Path(xml_path).read_text(encoding="utf-8")
    payload = call(
        ctx,
        "POST",
        f"/api/projects/{pid}/elements/mobile",
        data={"xml": xml, "platform": platform, "page_name": page_name},
    )
    emit(ctx, payload)


@elements_group.command("generate-case")
@project_option
@click.option("--page", "page_id", type=int, default=None)
@click.option("--element", "element_ids", type=int, multiple=True, help="元素 ID，可重复")
@click.option("--title", default="", help="用例标题")
@click.pass_context
def elements_generate_case(
    ctx: click.Context,
    project_id: int | None,
    page_id: int | None,
    element_ids: tuple[int, ...],
    title: str,
) -> None:
    """从页面元素生成 UI 用例。"""
    pid = resolve_pid(ctx, project_id)
    payload = call(
        ctx,
        "POST",
        f"/api/projects/{pid}/elements/generate-case",
        data={"page_id": page_id, "element_ids": list(element_ids), "title": title},
    )
    print_success(ctx, payload, f"UI 用例已生成：{payload.get('code') or payload.get('id')}")


# ---------------------------------------------------------------------------
# test data
# ---------------------------------------------------------------------------


@asset_group.group("testdata")
def testdata_group() -> None:
    """测试数据工厂。"""


@testdata_group.command("list")
@project_option
@click.pass_context
def testdata_list(ctx: click.Context, project_id: int | None) -> None:
    pid = resolve_pid(ctx, project_id)
    payload = call(ctx, "GET", f"/api/projects/{pid}/testdata/")
    if json_mode(ctx):
        return emit(ctx, payload)
    rows = [b for b in pick(payload, "batches") if isinstance(b, dict)]
    if not rows:
        click.echo("（没有测试数据批次）")
        return
    click.echo(
        table(
            ["ID", "类型", "Run ID", "数量", "创建时间"],
            [[b.get("id"), b.get("kind"), b.get("run_id"), b.get("count"), b.get("created_at")] for b in rows],
            max_width=34,
        )
    )


@testdata_group.command("generate")
@project_option
@click.option("--kind", type=click.Choice(["user", "order", "product", "address"]), default="user")
@click.option("--count", type=int, default=10, show_default=True)
@click.option("--run-id", default="", help="自定义 run id（清理时使用）")
@click.pass_context
def testdata_generate(
    ctx: click.Context, project_id: int | None, kind: str, count: int, run_id: str
) -> None:
    pid = resolve_pid(ctx, project_id)
    payload = call(
        ctx,
        "POST",
        f"/api/projects/{pid}/testdata/",
        data={"kind": kind, "count": count, "run_id": run_id},
    )
    print_success(ctx, payload, f"已生成 {payload.get('count')} 条 {kind} 数据（run {payload.get('run_id')}）")


@testdata_group.command("detail")
@click.argument("batch_id", type=int)
@click.pass_context
def testdata_detail(ctx: click.Context, batch_id: int) -> None:
    payload = call(ctx, "GET", f"/api/testdata/{batch_id}/")
    emit(ctx, payload)


@testdata_group.command("cleanup")
@project_option
@click.option("--run-id", default=None)
@click.option("--batch-id", type=int, default=None)
@click.pass_context
def testdata_cleanup(
    ctx: click.Context, project_id: int | None, run_id: str | None, batch_id: int | None
) -> None:
    pid = resolve_pid(ctx, project_id)
    if not run_id and not batch_id:
        raise click.ClickException("需要 --run-id 或 --batch-id")
    payload = call(
        ctx,
        "POST",
        f"/api/projects/{pid}/testdata/cleanup",
        data={"run_id": run_id, "batch_id": batch_id},
    )
    print_success(ctx, payload, f"已清理 {payload.get('deleted_batches')} 个批次")


# ---------------------------------------------------------------------------
# discovery
# ---------------------------------------------------------------------------


@asset_group.group("discovery")
def discovery_group() -> None:
    """接口发现与契约。"""


@discovery_group.command("list")
@project_option
@click.pass_context
def discovery_list(ctx: click.Context, project_id: int | None) -> None:
    pid = resolve_pid(ctx, project_id)
    payload = call(ctx, "GET", f"/api/projects/{pid}/discover/")
    if json_mode(ctx):
        return emit(ctx, payload)
    rows = [r for r in pick(payload, "apis") if isinstance(r, dict)]
    if not rows:
        click.echo("（没有已发现接口）")
        return
    click.echo(
        table(
            ["方法", "路径", "摘要", "来源", "位置"],
            [[r.get("method"), r.get("path"), r.get("summary"), r.get("source"), r.get("location")] for r in rows],
            max_width=44,
        )
    )


@discovery_group.command("scan")
@project_option
@click.option("--path", "code_path", required=True, help="代码目录")
@click.pass_context
def discovery_scan(ctx: click.Context, project_id: int | None, code_path: str) -> None:
    pid = resolve_pid(ctx, project_id)
    payload = call(
        ctx, "POST", f"/api/projects/{pid}/discover/", data={"path": code_path}
    )
    emit(ctx, payload)


@discovery_group.command("postman")
@project_option
@click.option("--file", "file_path", type=click.Path(exists=True, dir_okay=False), required=True)
@click.pass_context
def discovery_postman(ctx: click.Context, project_id: int | None, file_path: str) -> None:
    pid = resolve_pid(ctx, project_id)
    text = Path(file_path).read_text(encoding="utf-8")
    try:
        import json

        collection = json.loads(text)
    except ValueError as exc:
        raise click.ClickException(f"Postman 集合不是合法 JSON：{exc}") from exc
    payload = call(
        ctx,
        "POST",
        f"/api/projects/{pid}/discover/postman",
        data={"collection": collection},
    )
    print_success(ctx, payload, f"已导入 {payload.get('discovered')} 个接口")


@discovery_group.command("generate-cases")
@project_option
@click.option("--data", "raw", default=None, help="生成参数 JSON 或 @file.json")
@click.pass_context
def discovery_generate_cases(ctx: click.Context, project_id: int | None, raw: str | None) -> None:
    pid = resolve_pid(ctx, project_id)
    payload = call(
        ctx,
        "POST",
        f"/api/projects/{pid}/discover/generate-cases",
        data=load_json_object(raw),
    )
    emit(ctx, payload)


@discovery_group.command("contract")
@project_option
@click.pass_context
def discovery_contract(ctx: click.Context, project_id: int | None) -> None:
    pid = resolve_pid(ctx, project_id)
    payload = call(ctx, "GET", f"/api/projects/{pid}/api-contract")
    emit(ctx, payload)


# ---------------------------------------------------------------------------
# knowledge
# ---------------------------------------------------------------------------


@asset_group.group("knowledge")
def knowledge_group() -> None:
    """项目知识库。"""


@knowledge_group.command("show")
@project_option
@click.pass_context
def knowledge_show(ctx: click.Context, project_id: int | None) -> None:
    pid = resolve_pid(ctx, project_id)
    payload = call(ctx, "GET", f"/api/projects/{pid}/knowledge")
    if json_mode(ctx):
        return emit(ctx, payload)
    stats = payload.get("stats") or {}
    click.echo(
        kv_table(
            [
                ("版本", payload.get("version")),
                ("状态", payload.get("status")),
                ("需求 / 接口", f"{stats.get('requirements', 0)} / {stats.get('apis', 0)}"),
                ("页面 / 元素", f"{stats.get('pages', 0)} / {stats.get('elements', 0)}"),
                ("用例 / 缺陷", f"{stats.get('testcases', 0)} / {stats.get('defects', 0)}"),
                ("执行", stats.get("executions", 0)),
            ]
        )
    )


@knowledge_group.command("rebuild")
@project_option
@click.option("--code-path", default="", help="代码目录")
@click.option("--db-path", default="", help="数据库文件")
@click.option("--schema-from", default="", help="schema 来源")
@click.pass_context
def knowledge_rebuild(
    ctx: click.Context, project_id: int | None, code_path: str, db_path: str, schema_from: str
) -> None:
    pid = resolve_pid(ctx, project_id)
    payload = call(
        ctx,
        "POST",
        f"/api/projects/{pid}/knowledge/rebuild",
        data={"code_path": code_path, "db_path": db_path, "schema_from": schema_from},
    )
    print_success(ctx, payload, f"知识库已重建：v{payload.get('version')}")


@knowledge_group.command("search")
@project_option
@click.argument("query")
@click.pass_context
def knowledge_search(ctx: click.Context, project_id: int | None, query: str) -> None:
    pid = resolve_pid(ctx, project_id)
    payload = call(
        ctx, "GET", f"/api/projects/{pid}/knowledge/search", params={"q": query}
    )
    if json_mode(ctx):
        return emit(ctx, payload)
    hits = payload.get("hits") or []
    if not hits:
        click.echo(payload.get("note") or "（没有命中）")
        return
    click.echo(
        table(
            ["路径", "标签", "摘要"],
            [[h.get("path"), h.get("label"), h.get("snippet") or h.get("text")] for h in hits],
            max_width=56,
        )
    )


@knowledge_group.command("versions")
@project_option
@click.pass_context
def knowledge_versions(ctx: click.Context, project_id: int | None) -> None:
    pid = resolve_pid(ctx, project_id)
    payload = call(ctx, "GET", f"/api/projects/{pid}/knowledge/versions")
    if json_mode(ctx):
        return emit(ctx, payload)
    rows = [v for v in pick(payload, "versions") if isinstance(v, dict)]
    click.echo(
        table(
            ["版本", "构建时间", "需求", "用例"],
            [
                [
                    v.get("version"),
                    v.get("built_at"),
                    (v.get("stats") or {}).get("requirements", 0),
                    (v.get("stats") or {}).get("testcases", 0),
                ]
                for v in rows
            ],
            max_width=30,
        )
    )


# ---------------------------------------------------------------------------
# environment
# ---------------------------------------------------------------------------


@asset_group.group("env")
def env_group() -> None:
    """环境自检与临时环境配方。"""


@env_group.command("check")
@project_option
@click.pass_context
def env_check(ctx: click.Context, project_id: int | None) -> None:
    """检查执行环境（数据库、Playwright、大模型等）。"""
    pid = resolve_pid(ctx, project_id)
    payload = call(ctx, "GET", f"/api/projects/{pid}/environments/check")
    if json_mode(ctx):
        return emit(ctx, payload)
    checks = payload.get("checks") or []
    click.echo(
        table(
            ["检查项", "结果", "说明"],
            [
                [c.get("name"), "通过" if c.get("ok") else "缺失", c.get("note") or ""]
                for c in checks
            ],
            max_width=60,
        )
    )


@env_group.command("provision")
@project_option
@click.pass_context
def env_provision(ctx: click.Context, project_id: int | None) -> None:
    """自动准备执行环境。"""
    pid = resolve_pid(ctx, project_id)
    payload = call(ctx, "POST", f"/api/projects/{pid}/environments/provision", data={})
    emit(ctx, payload)


@env_group.command("recipes")
@project_option
@click.pass_context
def env_recipes(ctx: click.Context, project_id: int | None) -> None:
    """列出临时环境配方。"""
    pid = resolve_pid(ctx, project_id)
    payload = call(ctx, "GET", f"/api/projects/{pid}/env-recipes")
    if json_mode(ctx):
        return emit(ctx, payload)
    rows = [r for r in pick(payload, "recipes") if isinstance(r, dict)]
    if not rows:
        click.echo("（没有环境配方）")
        return
    click.echo(
        table(
            ["ID", "名称", "状态", "服务"],
            [
                [
                    r.get("id"),
                    r.get("name"),
                    r.get("status"),
                    "，".join(str(s.get("name", s)) if isinstance(s, dict) else str(s) for s in (r.get("services") or [])),
                ]
                for r in rows
            ],
            max_width=40,
        )
    )


@env_group.command("recipe-create")
@project_option
@click.option("--name", required=True)
@click.option("--compose", "compose_path", type=click.Path(exists=True, dir_okay=False), required=True)
@click.pass_context
def env_recipe_create(
    ctx: click.Context, project_id: int | None, name: str, compose_path: str
) -> None:
    pid = resolve_pid(ctx, project_id)
    compose_yaml = Path(compose_path).read_text(encoding="utf-8")
    payload = call(
        ctx,
        "POST",
        f"/api/projects/{pid}/env-recipes",
        data={"name": name, "compose_yaml": compose_yaml},
    )
    print_success(ctx, payload, f"环境配方已创建：#{payload.get('id')}")


@env_group.command("recipe-action")
@click.argument("recipe_id", type=int)
@click.argument("action", type=click.Choice(["up", "down"]))
@click.option("--remove-volumes", is_flag=True)
@click.pass_context
def env_recipe_action(
    ctx: click.Context, recipe_id: int, action: str, remove_volumes: bool
) -> None:
    payload = call(
        ctx,
        "POST",
        f"/api/env-recipes/{recipe_id}/{action}",
        data={"remove_volumes": remove_volumes},
    )
    print_success(ctx, payload, f"环境配方 #{recipe_id} 已 {action}")
