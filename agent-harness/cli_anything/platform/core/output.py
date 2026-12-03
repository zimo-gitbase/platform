"""JSON / table output helpers shared by every command."""

from __future__ import annotations

import json
import unicodedata
from typing import Any, Callable, Iterable, Sequence

import click


def json_mode(ctx: click.Context) -> bool:
    return bool((ctx.obj or {}).get("json"))


def dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, indent=2, default=str)


def emit(ctx: click.Context, payload: Any, table: Callable[[Any], str] | None = None) -> Any:
    """Print a payload. ``--json`` always wins over the human table."""
    if json_mode(ctx):
        click.echo(dumps(payload))
    elif table is not None:
        rendered = table(payload)
        if rendered:
            click.echo(rendered)
    else:
        click.echo(dumps(payload))
    return payload


def display_width(text: str) -> int:
    width = 0
    for ch in text:
        width += 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1
    return width


def truncate(text: Any, limit: int = 60) -> str:
    value = "" if text is None else str(text)
    value = value.replace("\n", " ").replace("\r", " ").strip()
    if limit <= 0 or display_width(value) <= limit:
        return value
    out = ""
    width = 0
    for ch in value:
        step = 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1
        if width + step > limit - 1:
            break
        out += ch
        width += step
    return out + "…"


def _pad(text: str, width: int) -> str:
    return text + " " * max(0, width - display_width(text))


def table(headers: Sequence[str], rows: Iterable[Sequence[Any]], *, max_width: int = 60) -> str:
    headers = [str(h) for h in headers]
    normalized: list[list[str]] = []
    for row in rows:
        normalized.append([truncate(cell, max_width) for cell in row])
    widths = [display_width(h) for h in headers]
    for row in normalized:
        for idx, cell in enumerate(row):
            if idx < len(widths):
                widths[idx] = max(widths[idx], display_width(cell))
    header_line = "  ".join(_pad(h, widths[i]) for i, h in enumerate(headers)).rstrip()
    rule = "  ".join("─" * widths[i] for i in range(len(headers)))
    lines = [header_line, rule]
    for row in normalized:
        lines.append("  ".join(_pad(cell, widths[i]) for i, cell in enumerate(row)).rstrip())
    return "\n".join(lines)


def kv_table(items: Sequence[tuple[str, Any]]) -> str:
    width = max((display_width(str(k)) for k, _ in items), default=0)
    return "\n".join(
        f"{_pad(str(key), width)}  {'' if value is None else value}" for key, value in items
    )


def section(title: str) -> str:
    return f"\n{title}\n" + "─" * max(8, display_width(title))


def pick(payload: Any, key: str) -> list[Any]:
    if isinstance(payload, dict):
        value = payload.get(key)
        if isinstance(value, list):
            return value
        if value is None:
            return []
    if isinstance(payload, list):
        return payload
    return []
