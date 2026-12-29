"""Persistent browser commands over the same project/user API as the Platform UI."""
import click
from .common import call, project_id, render

def _api(ctx, suffix="", data=None, include_image=False):
    result=call(ctx,"POST",f"/api/projects/{project_id(ctx)}/browser-sessions"+suffix,data=data or {})
    if not include_image and isinstance(result,dict) and isinstance(result.get("state"),dict):
        result["state"].pop("screenshot",None)
    return render(ctx,result)

@click.group("browser")
def browser_group():
    """真实持久浏览器：打开、快照、操作、关闭。"""

@browser_group.command("open")
@click.argument("url")
@click.option("--allow-writes",is_flag=True,help="仅供授权隔离测试环境：允许写请求")
@click.pass_context
def open_session(ctx,url,allow_writes):
    return _api(ctx,data={"url":url,"allow_writes":allow_writes})

@browser_group.command("list")
@click.pass_context
def list_sessions(ctx):
    return _api(ctx,"/list")

@browser_group.command("snapshot")
@click.argument("session_id")
@click.option("--refresh",is_flag=True,help="重新捕获并更新 revision")
@click.option("--include-image",is_flag=True,help="显式输出截图 data URL，不自动下载")
@click.pass_context
def snapshot(ctx,session_id,refresh,include_image):
    return _api(ctx,f"/{session_id}/"+("action" if refresh else "latest"),
                {"action":"snapshot"} if refresh else {},include_image)

@browser_group.command("action")
@click.argument("session_id")
@click.argument("action",type=click.Choice(["click","click_point","fill","press","back","navigate","scroll","wait"]))
@click.option("--revision",type=int,required=True)
@click.option("--target")
@click.option("--value",help="测试输入；敏感数据应在平台面板手动输入")
@click.option("--key")
@click.option("--url")
@click.option("--x",type=float)
@click.option("--y",type=float)
@click.option("--delta",type=float)
@click.option("--ms",type=int)
@click.pass_context
def do_action(ctx,session_id,action,revision,**kwargs):
    data={"action":action,"revision":revision,**{k:v for k,v in kwargs.items() if v is not None}}
    return _api(ctx,f"/{session_id}/action",data)

@browser_group.command("visual")
@click.argument("session_id")
@click.option("--revision",type=int,required=True)
@click.option("--question",default="识别当前页面及可见导航")
@click.option("--consent",is_flag=True,help="确认允许向配置的模型服务发送当前截图")
@click.pass_context
def visual(ctx,session_id,revision,question,consent):
    if not consent:
        raise click.ClickException("需要 --consent 明确确认截图传输")
    return _api(ctx,f"/{session_id}/visual",{"revision":revision,"question":question,"consent":True})

@browser_group.command("close")
@click.argument("session_id")
@click.pass_context
def close_session(ctx,session_id):
    return _api(ctx,f"/{session_id}/close")
