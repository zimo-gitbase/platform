"""Parsing helpers for CLI flags that accept JSON or a file."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import click


def load_json_value(raw: str | None, *, label: str = "JSON") -> Any:
    """Accept inline JSON, ``@path`` or ``-`` (stdin)."""
    if raw is None or raw == "":
        return None
    if raw == "-":
        import sys

        text = sys.stdin.read()
    elif raw.startswith("@"):
        path = Path(raw[1:]).expanduser()
        if not path.is_file():
            raise click.ClickException(f"{label} 文件不存在：{path}")
        text = path.read_text(encoding="utf-8")
    else:
        text = raw
    try:
        return json.loads(text)
    except ValueError as exc:
        hint = "（文件路径请写成 @path.json）" if not raw.startswith("@") else ""
        raise click.ClickException(f"{label} 不是合法 JSON：{exc}{hint}") from exc


def load_json_object(raw: str | None, *, label: str = "JSON") -> dict[str, Any]:
    value = load_json_value(raw, label=label)
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise click.ClickException(f"{label} 必须是 JSON 对象")
    return value


def merge(base: dict[str, Any], extra: dict[str, Any]) -> dict[str, Any]:
    """Shallow merge that lets explicit CLI flags win over ``--data``."""
    result = dict(extra)
    for key, value in base.items():
        if value is not None:
            result[key] = value
    return result
