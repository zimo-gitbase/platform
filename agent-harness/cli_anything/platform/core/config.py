"""Configuration resolution for cli-anything-platform.

Precedence (highest first):
    command line flag  >  environment variable  >  config file  >  default

The config file lives at ``$XDG_CONFIG_HOME/cli-anything-platform/config.json``
(``~/.config/...`` by default) and is written with mode 0600 because it can hold
an API token.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

DEFAULT_BASE_URL = "http://127.0.0.1:8000"
DEFAULT_TIMEOUT = 30.0
CONFIG_PATH_ENV = "CLI_ANYTHING_PLATFORM_CONFIG"

ENV_KEYS = {
    "base_url": "PLATFORM_BASE_URL",
    "token": "PLATFORM_TOKEN",
    "project_id": "PLATFORM_PROJECT",
    "timeout": "PLATFORM_TIMEOUT",
}

ALLOWED_KEYS = ("base_url", "token", "project_id", "timeout")


class ConfigError(RuntimeError):
    """Raised when the local config file cannot be read or validated."""


def config_path() -> Path:
    raw = os.environ.get(CONFIG_PATH_ENV, "").strip()
    if raw:
        return Path(raw).expanduser()
    root = os.environ.get("XDG_CONFIG_HOME", "").strip()
    base = Path(root).expanduser() if root else Path.home() / ".config"
    return base / "cli-anything-platform" / "config.json"


def load_config() -> dict[str, Any]:
    path = config_path()
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ConfigError(f"配置文件无法读取：{path}（{exc}）") from exc
    if not isinstance(data, dict):
        raise ConfigError(f"配置文件格式错误（应为 JSON 对象）：{path}")
    return data


def save_config(config: dict[str, Any]) -> Path:
    path = config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    payload = json.dumps(config, ensure_ascii=False, indent=2) + "\n"
    tmp.write_text(payload, encoding="utf-8")
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    tmp.replace(path)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    return path


def update_config(**values: Any) -> Path:
    """Set (or remove, with ``None``) config keys and persist them."""
    config = load_config()
    for key, value in values.items():
        if value is None:
            config.pop(key, None)
        else:
            config[key] = value
    return save_config(config)


def _parse_int(value: Any, label: str) -> int | None:
    if value is None or value == "":
        return None
    try:
        return int(value)
    except (TypeError, ValueError) as exc:
        raise ConfigError(f"{label} 必须是整数，当前值：{value!r}") from exc


def _parse_timeout(value: Any) -> float | None:
    if value is None or value == "":
        return None
    try:
        timeout = float(value)
    except (TypeError, ValueError) as exc:
        raise ConfigError(f"timeout 必须是数字，当前值：{value!r}") from exc
    if timeout <= 0:
        raise ConfigError("timeout 必须大于 0")
    return timeout


def validate_base_url(value: str) -> str:
    value = (value or "").strip().rstrip("/")
    if not value.startswith(("http://", "https://")):
        raise ConfigError("base_url 必须以 http:// 或 https:// 开头")
    return value


def resolve(
    cli_base_url: str | None = None,
    cli_token: str | None = None,
    cli_project: int | None = None,
    cli_timeout: float | None = None,
    config: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Resolve effective connection settings from flags, env and config."""
    config = load_config() if config is None else config

    raw_base = (
        cli_base_url
        or os.environ.get(ENV_KEYS["base_url"], "").strip()
        or str(config.get("base_url") or "").strip()
        or DEFAULT_BASE_URL
    )
    base_url = validate_base_url(raw_base)

    if cli_token is not None:
        token = cli_token.strip()
    else:
        token = (
            os.environ.get(ENV_KEYS["token"], "").strip()
            or str(config.get("token") or "").strip()
        )

    if cli_project is not None:
        project_id = _parse_int(cli_project, "project_id")
    else:
        env_project = os.environ.get(ENV_KEYS["project_id"], "").strip()
        project_id = _parse_int(env_project or config.get("project_id"), "project_id")

    if cli_timeout is not None:
        timeout = _parse_timeout(cli_timeout)
    else:
        env_timeout = os.environ.get(ENV_KEYS["timeout"], "").strip()
        timeout = _parse_timeout(env_timeout or config.get("timeout")) or DEFAULT_TIMEOUT

    return {
        "base_url": base_url,
        "token": token,
        "project_id": project_id,
        "timeout": float(timeout),
        "config_path": str(config_path()),
    }


def mask_token(token: str) -> str:
    if not token:
        return ""
    if len(token) <= 10:
        return "*" * len(token)
    return f"{token[:6]}…{token[-4:]}"
