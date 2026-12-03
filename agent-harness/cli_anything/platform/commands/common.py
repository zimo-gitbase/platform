"""Shared command helpers."""

from __future__ import annotations

from typing import Any, Callable, Iterable, Sequence

import click

from ..core.client import PlatformClient, PlatformError
from ..core.output import emit, json_mode, kv_table, pick, table
from ..core.projects import require_project


def client_of(ctx: click.Context) -> PlatformClient:
    return ctx.obj["client"]


def call(
    ctx: click.Context,
    method: str,
    path: str,
    *,
    data: Any = None,
    params: dict[str, Any] | None = None,
) -> Any:
    try:
        return client_of(ctx).request(method, path, data=data, params=params)
    except PlatformError as exc:
        raise click.ClickException(str(exc)) from exc


def download(ctx: click.Context, path: str, params: dict[str, Any] | None = None) -> bytes:
    try:
        return client_of(ctx).download(path, params=params)
    except PlatformError as exc:
        raise click.ClickException(str(exc)) from exc


def project_id(ctx: click.Context, explicit: int | None = None) -> int:
    try:
        return require_project(ctx, explicit)
    except PlatformError as exc:  # defensive, require_project already converts
        raise click.ClickException(str(exc)) from exc


def project_option(fn: Callable) -> Callable:
    return click.option(
        "-p",
        "--project",
        "project_id",
        type=int,
        default=None,
        help="项目 ID（默认取全局 --project / PLATFORM_PROJECT / 配置）",
    )(fn)


def render(ctx: click.Context, payload: Any, renderer: Callable[[Any], str] | None = None) -> Any:
    return emit(ctx, payload, renderer)


def list_renderer(
    key: str,
    headers: Sequence[str],
    row: Callable[[dict[str, Any]], Sequence[Any]],
) -> Callable[[Any], str]:
    def renderer(payload: Any) -> str:
        rows = [item for item in pick(payload, key) if isinstance(item, dict)]
        if not rows:
            return "（无数据）"
        return table(headers, [row(item) for item in rows])

    return renderer


def fetch_paged(
    ctx: click.Context,
    path: str,
    key: str,
    *,
    limit: int = 20,
    offset: int = 0,
    all_rows: bool = False,
    params: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Fetch a ``{key, has_more}`` collection, optionally walking every page."""
    base_params = dict(params or {})
    if not all_rows:
        result = call(ctx, "GET", path, params={**base_params, "limit": limit, "offset": offset})
        return [x for x in pick(result, key) if isinstance(x, dict)]

    rows: list[dict[str, Any]] = []
    cursor = 0
    for _ in range(200):
        result = call(ctx, "GET", path, params={**base_params, "limit": 200, "offset": cursor})
        batch = [x for x in pick(result, key) if isinstance(x, dict)]
        rows.extend(batch)
        if not result.get("has_more") or not batch:
            break
        cursor += 200
    return rows[offset:] if offset else rows


def detail_lines(
    title: str,
    fields: Sequence[tuple[str, Any]],
    sections: Iterable[tuple[str, Sequence[str], Sequence[Sequence[Any]]]] = (),
) -> str:
    lines = [f"{title}", "─" * max(8, len(title)), kv_table(fields)]
    for heading, headers, rows in sections:
        lines.append("")
        lines.append(heading)
        if rows:
            lines.append(table(headers, rows))
        else:
            lines.append("（无）")
    return "\n".join(lines)


def show_detail(
    ctx: click.Context,
    payload: Any,
    *,
    title: str,
    fields: Sequence[tuple[str, Any]],
    sections: Iterable[tuple[str, Sequence[str], Sequence[Sequence[Any]]]] = (),
) -> Any:
    if json_mode(ctx):
        return emit(ctx, payload)
    click.echo(detail_lines(title, fields, sections))
    return payload


def print_success(ctx: click.Context, payload: Any, message: str) -> Any:
    if json_mode(ctx):
        return emit(ctx, payload)
    click.echo(click.style("✓ ", fg="green", bold=True) + message)
    return payload
