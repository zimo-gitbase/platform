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
@click.option("--runtime-id",default=None,help="使用项目源码预览的稳定引用")
@click.pass_context
def open_session(ctx,url,allow_writes,runtime_id):
    return _api(ctx,data={"url":url,"allow_writes":allow_writes,"runtime_id":runtime_id})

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
@click.argument("action",type=click.Choice(["click","click_point","fill","press","back","navigate","scroll","wait","discover","explore"]))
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

@browser_group.command("api-access")
@click.argument("session_id")
@click.argument("origin")
@click.argument("decision", type=click.Choice(["approve","revoke"]))
@click.option("--revision",type=int,required=True)
@click.option("--confirm",is_flag=True,help="确认当前会话中已观察到的精确 HTTPS API 来源，仅只读请求")
@click.pass_context
def api_access(ctx,session_id,origin,decision,revision,confirm):
    if not confirm:raise click.ClickException("需要 --confirm 明确确认")
    return _api(ctx,f"/{session_id}/api-access",{"origin":origin,"decision":decision,"revision":revision,"confirm":True})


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

@browser_group.command("vision-probe")
@click.argument("session_id")
@click.option("--revision",type=int,required=True)
@click.option("--consent",is_flag=True,help="授权一次模型能力检测；不发送业务截图")
@click.pass_context
def vision_probe(ctx,session_id,revision,consent):
    if not consent:raise click.ClickException("需要 --consent 确认模型调用")
    return _api(ctx,f"/{session_id}/vision-probe",{"revision":revision,"consent":True})

@browser_group.command("visual-next")
@click.argument("session_id")
@click.option("--revision",type=int,required=True)
@click.option("--goal",default="探索当前页面的下一处真实导航")
@click.option("--consent",is_flag=True,help="授权向配置模型发送当前截图")
@click.option("--execute-safe",is_flag=True,help="仅自动执行 Runner 二次校验的安全导航")
@click.option("--probe-proof",default="",help="视觉能力自检通过后返回的本会话凭据")
@click.pass_context
def visual_next(ctx,session_id,revision,goal,consent,execute_safe,probe_proof):
    if not consent:raise click.ClickException("需要 --consent 确认截图传输")
    return _api(ctx,f"/{session_id}/visual-next",{"revision":revision,"consent":True,"goal":goal,"execute_safe":execute_safe,"probe_proof":probe_proof})

@browser_group.command("close")
@click.argument("session_id")
@click.pass_context
def close_session(ctx,session_id):
    return _api(ctx,f"/{session_id}/close")


@browser_group.command("source-open")
@click.argument("source_type",type=click.Choice(["local","github"]))
@click.argument("source_address")
@click.option("--subpath",default="")
@click.option("--branch",default="")
@click.option("--allow-build",is_flag=True,help="明确授权隔离 Docker 构建及依赖下载")
@click.pass_context
def source_open(ctx,source_type,source_address,subpath,branch,allow_build):
    return render(ctx,call(ctx,"POST",f"/api/projects/{project_id(ctx)}/source-previews",
        data={"source_type":source_type,"source_address":source_address,"subpath":subpath,"branch":branch,"allow_build":allow_build}))

@browser_group.command("source-list")
@click.pass_context
def source_list(ctx):
    return render(ctx,call(ctx,"POST",f"/api/projects/{project_id(ctx)}/source-previews/list",data={}))

@browser_group.command("source-close")
@click.argument("runtime_id")
@click.pass_context
def source_close(ctx,runtime_id):
    return render(ctx,call(ctx,"POST",f"/api/projects/{project_id(ctx)}/source-previews/{runtime_id}/close",data={}))


@browser_group.command("sources")
@click.pass_context
def available_sources(ctx):
    """列出当前项目可选的源码登记项。"""
    return render(ctx, call(ctx, "POST", f"/api/projects/{project_id(ctx)}/requirement-discovery/sources", data={}))


@browser_group.command("trace")
@click.argument("session_id")
@click.option("--revision", type=int, required=True, help="待核对的浏览器快照版本")
@click.option("--source-id", type=int, multiple=True, help="本项目已授权的代码源，可重复指定")
@click.pass_context
def trace(ctx, session_id, revision, source_id):
    """用运行脚本指纹定位源码和构建映射，不把时间窗口认作调用证据。"""
    return render(ctx, call(ctx, "POST", f"/api/projects/{project_id(ctx)}/requirement-discovery/trace",
                            data={"session_id": session_id, "revision": revision, "source_ids": list(source_id)}))


@browser_group.command("atoms-preview")
@click.argument("session_id")
@click.option("--revision", type=int, required=True)
@click.option("--source-id", type=int, multiple=True)
@click.option("--technical-module-id",type=int)
@click.pass_context
def atoms_preview(ctx, session_id, revision, source_id,technical_module_id):
    """从实际页面和源码证据生成待审核原子需求，不保存。"""
    return render(ctx,call(ctx,"POST",f"/api/projects/{project_id(ctx)}/requirement-discovery/atomic-preview",
        data={"session_id":session_id,"revision":revision,"source_ids":list(source_id),"technical_module_id":technical_module_id}))


@browser_group.command("atoms-save")
@click.argument("session_id")
@click.option("--revision", type=int, required=True)
@click.option("--source-id", type=int, multiple=True)
@click.option("--technical-module-id",type=int)
@click.option("--fingerprint",required=True)
@click.option("--selected",multiple=True,required=True,help="审核后选中的候选 origin_key")
@click.option("--confirm",is_flag=True)
@click.pass_context
def atoms_save(ctx,session_id,revision,source_id,technical_module_id,fingerprint,selected,confirm):
    """仅保存已审核的候选，不覆盖或归档历史需求。"""
    if not confirm:raise click.ClickException("需要 --confirm 明确确认")
    return render(ctx,call(ctx,"POST",f"/api/projects/{project_id(ctx)}/requirement-discovery/atomic-save",
        data={"session_id":session_id,"revision":revision,"source_ids":list(source_id),"fingerprint":fingerprint,
              "technical_module_id":technical_module_id,"selected":list(selected),"confirm":True}))
