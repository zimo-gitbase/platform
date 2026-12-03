"""``config`` and ``auth`` command groups."""

from __future__ import annotations

from typing import Any

import click

from ..core.config import (
    ALLOWED_KEYS,
    ConfigError,
    ENV_KEYS,
    config_path,
    load_config,
    mask_token,
    save_config,
    validate_base_url,
)
from ..core.output import emit, json_mode, kv_table
from .common import call, print_success


def _update(**values: Any) -> None:
    config = load_config()
    for key, value in values.items():
        if value is None:
            config.pop(key, None)
        else:
            config[key] = value
    try:
        save_config(config)
    except (OSError, ConfigError) as exc:
        raise click.ClickException(f"配置保存失败：{exc}") from exc


@click.group("config")
def config_group() -> None:
    """查看与修改本地连接配置。"""


@config_group.command("show")
@click.pass_context
def config_show(ctx: click.Context) -> None:
    """显示实际生效的配置（Token 会打码）。"""
    obj = ctx.obj
    payload = {
        "config_path": obj["config_path"],
        "base_url": obj["base_url"],
        "token": mask_token(obj["token"]),
        "project_id": obj["project_id"],
        "timeout": obj["timeout"],
        "env": {k: v for k, v in ENV_KEYS.items()},
    }
    if json_mode(ctx):
        return emit(ctx, payload)
    click.echo(
        kv_table(
            [
                ("配置文件", obj["config_path"]),
                ("base_url", obj["base_url"]),
                ("token", mask_token(obj["token"]) or "（未设置）"),
                ("project_id", obj["project_id"] or "（未设置）"),
                ("timeout", f"{obj['timeout']}s"),
            ]
        )
    )


@config_group.command("path")
def config_path_cmd() -> None:
    """打印配置文件路径。"""
    click.echo(config_path())


@config_group.command("set")
@click.argument("key", type=click.Choice(ALLOWED_KEYS))
@click.argument("value")
@click.pass_context
def config_set(ctx: click.Context, key: str, value: str) -> None:
    """设置配置项：base_url / token / project_id / timeout。"""
    normalized: Any = value
    if key == "base_url":
        try:
            normalized = validate_base_url(value)
        except ConfigError as exc:
            raise click.ClickException(str(exc)) from exc
    elif key == "project_id":
        try:
            normalized = int(value)
        except ValueError as exc:
            raise click.ClickException("project_id 必须是整数") from exc
    elif key == "timeout":
        try:
            normalized = float(value)
        except ValueError as exc:
            raise click.ClickException("timeout 必须是数字") from exc
    _update(**{key: normalized})
    shown = mask_token(str(normalized)) if key == "token" else normalized
    print_success(ctx, {"ok": True, "key": key, "value": shown}, f"已保存 {key} = {shown}")


@config_group.command("unset")
@click.argument("key", type=click.Choice(ALLOWED_KEYS))
@click.pass_context
def config_unset(ctx: click.Context, key: str) -> None:
    """删除一个配置项。"""
    _update(**{key: None})
    print_success(ctx, {"ok": True, "unset": key}, f"已删除配置项 {key}")


# ---------------------------------------------------------------------------
# auth
# ---------------------------------------------------------------------------


@click.group("auth")
def auth_group() -> None:
    """登录、登出与账号信息。"""


@auth_group.command("login")
@click.option("--username", "-u", prompt=True, help="用户名")
@click.option("--password", prompt=True, hide_input=True, help="密码")
@click.option("--save/--no-save", default=True, show_default=True, help="把 Token 写入本地配置")
@click.pass_context
def auth_login(ctx: click.Context, username: str, password: str, save: bool) -> None:
    """登录并签发 Bearer Token。"""
    payload = call(
        ctx,
        "POST",
        "/api/auth/login",
        data={"username": username, "password": password},
    )
    token = str(payload.get("token") or "")
    if save and token:
        _update(token=token)
    if json_mode(ctx):
        return emit(ctx, payload)
    click.echo(click.style("✓ 登录成功", fg="green", bold=True) + f"：{payload.get('username', username)}")
    if token:
        click.echo(("Token：" + token) if not save else "Token 已写入本地配置（config show 只会显示打码值）。")


@auth_group.command("logout")
@click.option("--keep-token", is_flag=True, help="仅通知服务端，不删除本地 Token")
@click.pass_context
def auth_logout(ctx: click.Context, keep_token: bool) -> None:
    """注销当前 Token。"""
    payload = call(ctx, "POST", "/api/auth/logout")
    if not keep_token:
        _update(token=None)
    print_success(ctx, payload, "已退出登录" if not keep_token else "服务端 Token 已注销")


@auth_group.command("me")
@click.pass_context
def auth_me(ctx: click.Context) -> None:
    """显示当前账号与初始化状态。"""
    payload = call(ctx, "GET", "/api/auth/me")
    if json_mode(ctx):
        return emit(ctx, payload)
    click.echo(
        kv_table(
            [
                ("用户", payload.get("username") or "（免登录/未登录）"),
                ("需要登录", "是" if payload.get("auth_required") else "否"),
                ("待初始化", "是" if payload.get("setup_needed") else "否"),
                ("管理员", "是" if payload.get("is_staff") else "否"),
            ]
        )
    )


@auth_group.command("setup")
@click.option("--username", "-u", default="steven", show_default=True)
@click.option("--password", prompt=True, hide_input=True, confirmation_prompt=True)
@click.pass_context
def auth_setup(ctx: click.Context, username: str, password: str) -> None:
    """首次初始化 Owner 账号（仅系统内还没有账号时可用）。"""
    payload = call(
        ctx,
        "POST",
        "/api/auth/setup",
        data={"username": username, "password": password},
    )
    token = str(payload.get("token") or "")
    if token:
        _update(token=token)
    print_success(ctx, payload, f"Owner 已创建：{payload.get('username', username)}")


@auth_group.command("users")
@click.pass_context
def auth_users(ctx: click.Context) -> None:
    """列出平台账号。"""
    payload = call(ctx, "GET", "/api/auth/users")
    if json_mode(ctx):
        return emit(ctx, payload)
    rows = payload.get("users") or []
    if not rows:
        click.echo("（无账号）")
        return
    click.echo(
        "\n".join(
            f"{u.get('id')}  {u.get('username')}  "
            f"{'管理员' if u.get('is_staff') else '成员'}  "
            f"{'启用' if u.get('is_active', True) else '停用'}"
            for u in rows
        )
    )


@auth_group.command("user-create")
@click.option("--username", "-u", required=True)
@click.option("--password", prompt=True, hide_input=True, confirmation_prompt=True)
@click.option("--staff", is_flag=True, help="创建为管理员")
@click.pass_context
def auth_user_create(ctx: click.Context, username: str, password: str, staff: bool) -> None:
    """创建账号（仅管理员）。"""
    payload = call(
        ctx,
        "POST",
        "/api/auth/users",
        data={"username": username, "password": password, "is_staff": staff},
    )
    print_success(ctx, payload, f"账号已创建：{payload.get('username', username)}")
