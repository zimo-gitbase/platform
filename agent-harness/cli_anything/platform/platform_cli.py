"""cli-anything-platform — a CLI harness over the platform REST API.

One-shot commands and an interactive REPL share the same Click command tree.
Every command supports ``--json`` for agent consumption.
"""

from __future__ import annotations

import os
import shlex
from typing import Any

import click

from . import __version__
from .commands.admin_cmd import admin_group
from .commands.asset_cmd import asset_group
from .commands.assets_cmd import defect_group, requirement_group, testcase_group
from .commands.config_cmd import auth_group, config_group
from .commands.execution_cmd import pipeline_group, plan_group, run_group
from .commands.project_cmd import project_group, status_cmd
from .commands.quality_cmd import quality_group
from .commands.raw_cmd import api_group
from .commands.browser_cmd import browser_group
from .core.client import PlatformClient
from .core.config import resolve

CONTEXT_SETTINGS = {"help_option_names": ["-h", "--help"], "max_content_width": 110}

EPILOG = """
示例:
  cli-anything-platform status
  cli-anything-platform project list
  cli-anything-platform -p 2 requirement list
  cli-anything-platform -p 2 testcase run 29 --base-url http://127.0.0.1:8840
  cli-anything-platform -p 2 quality gate --json
  cli-anything-platform api call GET /projects/2/report/

环境变量:
  PLATFORM_BASE_URL   后端地址（默认 http://127.0.0.1:8000）
  PLATFORM_TOKEN      Bearer Token
  PLATFORM_PROJECT    默认项目 ID
  PLATFORM_TIMEOUT    请求超时秒数
"""


@click.group(
    invoke_without_command=True,
    context_settings=CONTEXT_SETTINGS,
    epilog=EPILOG,
)
@click.option("--base-url", default=None, help="后端地址，如 http://127.0.0.1:8000")
@click.option("--token", default=None, help="Bearer Token（默认读 PLATFORM_TOKEN / 配置）")
@click.option("--project", "-p", "project_id", type=int, default=None, help="默认项目 ID")
@click.option("--timeout", type=float, default=None, help="请求超时秒数（默认 30）")
@click.option("--json", "as_json", is_flag=True, help="输出机器可读 JSON")
@click.version_option(__version__, "--version", "-V", prog_name="cli-anything-platform")
@click.pass_context
def cli(
    ctx: click.Context,
    base_url: str | None,
    token: str | None,
    project_id: int | None,
    timeout: float | None,
    as_json: bool,
) -> None:
    """platform 测试平台的命令行接口（需求、用例、缺陷、执行、质量与运维）。"""
    try:
        settings = resolve(
            cli_base_url=base_url,
            cli_token=token,
            cli_project=project_id,
            cli_timeout=timeout,
        )
    except Exception as exc:  # ConfigError and friends
        raise click.ClickException(str(exc)) from exc

    ctx.ensure_object(dict)
    ctx.obj.update(
        {
            "json": bool(as_json or os.environ.get("PLATFORM_JSON", "").strip() in ("1", "true", "yes")),
            "base_url": settings["base_url"],
            "token": settings["token"],
            "project_id": settings["project_id"],
            "timeout": settings["timeout"],
            "config_path": settings["config_path"],
            "client": PlatformClient(
                settings["base_url"], settings["token"], settings["timeout"]
            ),
        }
    )

    if ctx.invoked_subcommand is None:
        ctx.invoke(repl)


for group in (
    config_group,
    auth_group,
    project_group,
    requirement_group,
    testcase_group,
    defect_group,
    plan_group,
    pipeline_group,
    run_group,
    quality_group,
    asset_group,
    admin_group,
    api_group,
    browser_group,
):
    cli.add_command(group)
cli.add_command(status_cmd)


def _enable_json(ctx: click.Context, _param: click.Parameter, value: bool) -> None:
    if value:
        ctx.ensure_object(dict)
        ctx.obj["json"] = True


def _add_json_flag(command: click.Command) -> None:
    """Allow ``--json`` after any subcommand, not only on the root group."""
    if not any(getattr(p, "name", "") == "as_json" for p in command.params):
        command.params.append(
            click.Option(
                ["--json", "as_json"],
                is_flag=True,
                expose_value=False,
                callback=_enable_json,
                help="输出机器可读 JSON",
            )
        )
    if isinstance(command, click.Group):
        for child in command.commands.values():
            _add_json_flag(child)


for _command in cli.commands.values():
    _add_json_flag(_command)


REPL_HELP = {
    "status": "检查后端、登录、项目与资产规模",
    "project list / use <id>": "查看项目 / 设置默认项目",
    "requirement list|get|create|import": "需求资产",
    "testcase list|get|run <id>": "测试用例",
    "defect list|get|status|assign": "缺陷管理",
    "plan list|create|run": "测试计划",
    "pipeline list|create|get|report": "一键全流程",
    "run perf|security|chaos|fuzz|coverage|explore": "专项执行",
    "quality matrix|gate|risk|release": "质量度量",
    "asset elements|testdata|discovery|knowledge|env": "测试资产",
    "admin audit|maintenance|scheduler": "运维",
    "api call <METHOD> <PATH>": "调用任意 REST 端点",
    "config show|set": "连接配置",
    "help / exit": "帮助 / 退出",
}


@click.command("repl")
@click.pass_context
def repl(ctx: click.Context) -> None:
    """进入交互式 REPL（无子命令时默认进入）。"""
    from .utils.repl_skin import ReplSkin

    skin = ReplSkin("platform", version=__version__)
    skin.print_banner()
    skin.info("输入 help 查看命令，exit 退出。命令与一次性调用完全一致。")

    session = skin.create_prompt_session()
    prefix: list[str] = []
    if ctx.obj.get("json"):
        prefix.append("--json")
    if ctx.obj.get("project_id"):
        prefix.extend(["--project", str(ctx.obj["project_id"])])

    while True:
        try:
            context_label = f"project:{ctx.obj['project_id']}" if ctx.obj.get("project_id") else "no project"
            line = skin.get_input(session, context=context_label)
        except (EOFError, KeyboardInterrupt):
            skin.print_goodbye()
            return
        if not line:
            continue
        if line.lower() in ("exit", "quit", "q", ":q"):
            skin.print_goodbye()
            return
        if line.lower() in ("help", "?"):
            skin.help(REPL_HELP)
            continue
        try:
            argv = shlex.split(line)
        except ValueError as exc:
            skin.error(f"命令解析失败：{exc}")
            continue
        try:
            cli.main(
                args=prefix + argv,
                prog_name="cli-anything-platform",
                standalone_mode=False,
            )
        except click.ClickException as exc:
            skin.error(exc.format_message())
        except click.exceptions.Exit:
            pass
        except SystemExit as exc:
            if exc.code not in (0, None):
                skin.error(f"命令失败（exit {exc.code}）")
        except Exception as exc:  # noqa: BLE001 - REPL must survive one bad command
            skin.error(str(exc))


cli.add_command(repl)


def main() -> Any:
    return cli()


if __name__ == "__main__":
    main()
