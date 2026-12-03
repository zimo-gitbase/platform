"""Generic escape hatch for any platform REST endpoint."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import click

from ..core.output import emit
from ..core.parsing import load_json_value
from .common import call, download


def _parse_queries(pairs: tuple[str, ...]) -> dict[str, Any]:
    params: dict[str, Any] = {}
    for pair in pairs:
        if "=" not in pair:
            raise click.ClickException(f"--query 需要 key=value 形式：{pair!r}")
        key, value = pair.split("=", 1)
        if not key:
            raise click.ClickException(f"--query 的 key 不能为空：{pair!r}")
        params[key] = value
    return params


@click.group("api")
def api_group() -> None:
    """调用任意未封装的 REST 端点。"""


@api_group.command("call")
@click.argument("method", type=click.Choice(["GET", "POST", "PUT", "PATCH", "DELETE"], case_sensitive=False))
@click.argument("path")
@click.option("--data", "raw", default=None, help="请求体 JSON 或 @file.json")
@click.option("--query", "queries", multiple=True, help="查询参数 key=value，可重复")
@click.option("--output", "-o", type=click.Path(dir_okay=False), default=None, help="把响应写入文件")
@click.option("--raw", "raw_output", is_flag=True, help="按原始字节输出（配合 --output）")
@click.pass_context
def api_call(
    ctx: click.Context,
    method: str,
    path: str,
    raw: str | None,
    queries: tuple[str, ...],
    output: str | None,
    raw_output: bool,
) -> None:
    """例如：api call GET /projects/2/requirements/"""
    params = _parse_queries(queries)
    body = load_json_value(raw, label="--data") if raw is not None else None

    if output:
        target = Path(output).expanduser()
        if raw_output:
            payload = download(ctx, path, params=params or None)
            target.write_bytes(payload)
            click.echo(f"已写入 {target}（{len(payload)} bytes）")
            return
        payload = call(ctx, method.upper(), path, data=body, params=params or None)
        import json

        target.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        click.echo(f"已写入 {target}")
        return

    payload = call(ctx, method.upper(), path, data=body, params=params or None)
    emit(ctx, payload)
