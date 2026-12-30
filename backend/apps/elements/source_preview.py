"""Launch a loopback preview from an authorized repository or local project.

Only static/front-end artifacts are transferred to Runner. Arbitrary source build
scripts never run on the backend host; an explicitly enabled Docker build is the
only automatic build path. Full-stack targets require a separate runtime recipe.
"""
from __future__ import annotations
import base64, hashlib, json, os, pathlib, secrets, shutil, subprocess, sys, tempfile, threading
from urllib.parse import urlsplit
from django.core.cache import cache
import requests
from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from apps.core.api import current_operator,can_write_project,parse_body
from apps.projects.models import Project
from apps.requirements_mgmt.models import ProjectCodeSource
from apps.requirements_mgmt.repo_sources import (materialize_source,validate_local_path,
    validate_and_sanitize_github_url,validate_branch,validate_subpath)
from .browser_sessions import _runner_base

_EXT={"html","js","mjs","css","json","svg","png","jpg","jpeg","gif","webp","ico","woff","woff2","ttf","wasm","txt"}
_MAX=16*1024*1024

def local_allowed(path):
    roots=[pathlib.Path(x).expanduser().resolve() for x in os.environ.get("PLATFORM_PREVIEW_ROOTS","").split(os.pathsep) if x]
    return any(path.is_relative_to(root) for root in roots)

_PICKER_LOCK=threading.Lock()
_DIRECTORY_GRANT_PREFIX="source-preview-directory:"
_DIRECTORY_GRANT_TTL=1800

def _local_picker_request(request):
    if os.environ.get("PLATFORM_LOCAL_DIRECTORY_PICKER")!="1":
        return False
    # The production service must never open a desktop dialog. Vite proxies
    # local browser POSTs to 127.0.0.1, preserving the browser's Origin.
    try:
        origin=urlsplit(request.headers.get("Origin",""))
        return (request.META.get("REMOTE_ADDR") in ("127.0.0.1","::1")
            and origin.scheme in ("http","https")
            and origin.hostname in ("localhost","127.0.0.1","::1")
            and request.headers.get("Sec-Fetch-Site","same-origin")=="same-origin")
    except ValueError:
        return False

def _choose_directory():
    if sys.platform=="darwin":
        # Native macOS folder picker; no interpolated user input or shell.
        command=["/usr/bin/osascript","-e",
            'POSIX path of (choose folder with prompt "选择被测产品的项目文件夹")']
    elif sys.platform.startswith("linux") and shutil.which("zenity") and (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        command=["zenity","--file-selection","--directory","--title=选择被测产品的项目文件夹"]
    else:
        raise ValueError("当前服务端无法打开本机文件夹选择器；请在本机桌面启动 Platform，或使用已授权的服务端目录")
    try:
        result=subprocess.run(command,capture_output=True,text=True,timeout=180)
    except subprocess.TimeoutExpired:
        raise ValueError("选择文件夹超时，请重新点击选择")
    except OSError:
        raise ValueError("无法打开系统文件夹选择器，请确认 Platform 在本机桌面会话运行")
    if result.returncode!=0:
        if (sys.platform=="darwin" and "-128" in result.stderr) or (sys.platform.startswith("linux") and result.returncode==1):
            return None
        raise ValueError("系统文件夹选择器无法使用，请确认桌面会话可用")
    # Strip only the command's terminating newline, not spaces in filenames.
    selected=result.stdout.rstrip("\r\n")
    if not selected:
        return None
    root,err=validate_local_path(selected)
    if err or root is None:
        raise ValueError("选择的文件夹不可访问，请重新选择")
    return root

def _picked_root(project_id,operator_id,data):
    token=data.get("directory_grant")
    if not isinstance(token,str) or len(token)!=43 or any(c not in "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_" for c in token):
        return None
    entry=cache.get(_DIRECTORY_GRANT_PREFIX+token)
    if not isinstance(entry,dict) or entry.get("project")!=project_id or entry.get("operator")!=operator_id:
        return None
    return pathlib.Path(entry["path"])

def _authorized_root(path,selected):
    return local_allowed(path) or (selected is not None and path.is_relative_to(selected))

def _source(project,data,operator_id):
    selected=_picked_root(project.pk,operator_id,data)
    if data.get("source_id"):
        source=ProjectCodeSource.objects.filter(project=project,pk=data["source_id"],enabled=True).first()
        if not source:raise ValueError("仓库源不存在或未启用")
        if selected is None:
            prior=cache.get(f"source-preview-picked:{project.pk}:{operator_id}:{source.pk}")
            if isinstance(prior,str):selected=pathlib.Path(prior)
    else:
        typ=data.get("source_type")
        address=str(data.get("source_address") or "").strip()
        sub,err=validate_subpath(str(data.get("subpath") or ""))
        if err:raise ValueError(err)
        if typ=="local":
            root,err=validate_local_path(address,sub)
            if err:raise ValueError(err)
            base,err=validate_local_path(address)
            if err:raise ValueError(err)
            if not local_allowed(root) and (selected is None or base!=selected or not root.is_relative_to(selected)):
                raise ValueError("请点击本地目录输入框重新选择项目文件夹，或使用已授权的服务端目录")
            source,_=ProjectCodeSource.objects.get_or_create(project=project,source_type="local",
                local_path=address,subpath=sub,role="frontend",defaults={"name":"浏览器预览源码"})
        elif typ=="github":
            url,err=validate_and_sanitize_github_url(address)
            if err:raise ValueError(err)
            branch,err=validate_branch(str(data.get("branch") or ""))
            if err:raise ValueError(err)
            source,_=ProjectCodeSource.objects.get_or_create(project=project,source_type="github",
                repo_url=url,branch=branch,subpath=sub,role="frontend",defaults={"name":"浏览器预览源码"})
        else:raise ValueError("选择本地目录或 GitHub 仓库")
    if source.source_type=="local":
        root,err=validate_local_path(source.local_path,source.subpath)
        base,base_err=validate_local_path(source.local_path)
        if err or base_err or (not local_allowed(root) and (selected is None or base!=selected or not root.is_relative_to(selected))):
            raise ValueError("本地项目目录未授权或不可访问，请重新选择文件夹")
    root,meta=materialize_source(source)
    if root is None:raise ValueError("源码无法读取: "+str(meta.get("error",""))[:180])
    if source.source_type=="local":
        if not _authorized_root(root,selected):
            raise ValueError("本地目录已发生变化，请重新选择文件夹")
        # The same project/operator can reattach or reopen the selected source
        # through Master/CLI; never grant other projects or other directories.
        if selected is not None and root.is_relative_to(selected):
            cache.set(f"source-preview-picked:{project.pk}:{operator_id}:{source.pk}",str(selected),timeout=_DIRECTORY_GRANT_TTL)
    return root,source,meta

def _static(root):
    for candidate in (root/"dist",root/"build",root/"frontend"/"dist",root/"frontend"/"build"):
        if candidate.is_dir() and not candidate.is_symlink() and candidate.resolve().is_relative_to(root.resolve()) and (candidate/"index.html").is_file():
            return candidate
    if (root/"index.html").is_file() and not (root/"package.json").exists():
        return root
    return None

def _manifest(folder):
    return (folder/"package.json").is_file() and (folder/"package-lock.json").is_file()

def _copy_for_build(root,dest):
    total=0
    for fp in root.rglob("*"):
        rel=fp.relative_to(root)
        if any(part.startswith(".") or part in ("node_modules","dist","build","__pycache__") for part in rel.parts):continue
        if fp.is_symlink() or not fp.is_file():continue
        if not fp.resolve().is_relative_to(root.resolve()):continue
        total+=fp.stat().st_size
        if total>100*1024*1024:raise ValueError("构建源码超过100MiB预算")
        target=dest/rel;target.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(fp,target)
def _build(root,temp,allow):
    if not allow:raise ValueError("需要明确授权隔离 npm 构建（项目代码会执行，可能下载依赖）")
    if os.environ.get("PLATFORM_ENABLE_SOURCE_BUILD")!="1" or not shutil.which("docker"):
        raise ValueError("未配置隔离 Docker 源码构建；不会在平台宿主机执行项目脚本。可使用已构建 dist 或已启动的运行地址")
    folders=[f for f in (root,root/"frontend") if _manifest(f)]
    if len(folders)!=1:raise ValueError("无法唯一识别 npm 前端，请明确指定含 package-lock.json 的前端子目录")
    work=pathlib.Path(temp)/"work";work.mkdir();_copy_for_build(folders[0],work)
    config=json.loads((work/"package.json").read_text())
    if not isinstance(config.get("scripts",{}),dict) or not config["scripts"].get("build"):
        raise ValueError("没有明确 npm build 脚本")
    name="platform-preview-"+hashlib.sha256(str(work).encode()).hexdigest()[:16]
    command=["docker","run","--rm","--name",name,"--cap-drop","ALL","--security-opt","no-new-privileges","--pids-limit","128",
        "--user",f"{os.getuid()}:{os.getgid()}","--read-only","--tmpfs","/tmp:rw,nosuid,nodev,size=512m","-e","HOME=/tmp",
        "--memory","2g","--cpus","1","-v",f"{work}:/work","-w","/work","node:22-bookworm-slim","sh","-c","npm ci --ignore-scripts --no-audit --no-fund && npm run build"]
    try:
        result=subprocess.run(command,capture_output=True,text=True,timeout=240)
        if result.returncode:raise ValueError("隔离构建失败；检查项目锁文件和构建配置")
    except subprocess.TimeoutExpired:
        subprocess.run(["docker","rm","-f",name],capture_output=True,timeout=15)
        raise ValueError("隔离构建超时")
    static=_static(work)
    if not static:raise ValueError("构建未产生可识别的 dist/build index.html")
    return static

def _files(root):
    files=[];total=0
    for fp in sorted(root.rglob("*")):
        rel=fp.relative_to(root)
        if any(part.startswith(".") for part in rel.parts) or fp.is_symlink() or not fp.is_file() or not fp.resolve().is_relative_to(root.resolve()):continue
        if fp.suffix.lower().lstrip(".") not in _EXT:continue
        # Do not publish local .env/hidden files, lock files, source maps, databases or secrets.
        if fp.name in ("package.json","package-lock.json","tsconfig.json"):continue
        total+=fp.stat().st_size
        if total>_MAX or len(files)>=1500:raise ValueError("前端静态产物超过16MiB/1500文件的预览预算")
        files.append({"path":rel.as_posix(),"base64":base64.b64encode(fp.read_bytes()).decode("ascii")})
    if not any(f["path"]=="index.html" for f in files):raise ValueError("没有可用 index.html")
    return files

def _local_runner_key():
    override=os.environ.get("PLATFORM_RUNNER_LOCAL_KEY","")
    if override:return override
    checkout=pathlib.Path(__file__).resolve().parents[3]
    name=hashlib.sha256(str(checkout).encode()).hexdigest()[:24]+".key"
    keypath=pathlib.Path.home()/".cache"/"platform-runtime"/name
    try:
        info=keypath.lstat()
        if keypath.is_symlink() or not keypath.is_file() or info.st_mode&0o077 or info.st_uid!=os.getuid():
            return ""
        return keypath.read_text().strip()
    except OSError:return ""

def _request(path,data):
    token=os.environ.get("EXECUTOR_TS_TOKEN","")
    headers={"Authorization":"Bearer "+token} if token else {}
    if path=="/runtime-previews/local":
        try:
            if urlsplit(_runner_base()).hostname not in ("localhost","127.0.0.1","::1"):
                return {"ok":False,"error":"本机运行要求 Runner 与 Platform 在同一台电脑"},403
        except ValueError:return {"ok":False,"error":"Runner 地址无效"},400
        key=_local_runner_key()
        if len(key)!=64 or any(c not in "0123456789abcdef" for c in key):
            return {"ok":False,"error":"本机运行服务未初始化，请重新运行 sh start-runner.sh"},400
        headers["X-Platform-Local-Key"]=key
    try:
        r=requests.post(_runner_base()+path,json=data,headers=headers,timeout=(5,45),allow_redirects=False)
        return r.json(),r.status_code
    except (requests.RequestException,ValueError):return {"ok":False,"error":"Runner 预览服务不可用"},502

def source_preview_command(project_id,operator_id,command="open",runtime_id="",payload=None):
    from django.contrib.auth import get_user_model
    user=get_user_model().objects.filter(pk=operator_id).first()
    project=Project.objects.filter(pk=project_id).first()
    if not user or not project or not can_write_project(user,project):return {"ok":False,"error":"无项目操作权限"},403
    payload=payload if isinstance(payload,dict) else {};owner=f"p{project_id}:u{user.pk}"
    try:
        if command=="list":result,status=_request("/runtime-previews/list",{"owner":owner})
        elif command in ("close","status") and len(runtime_id)==36 and all(c in "0123456789abcdef-" for c in runtime_id):
            result,status=_request(f"/runtime-previews/{runtime_id}/{command}",{"owner":owner})
        elif command=="open":
            local_run=payload.get("launch_mode")=="local_runtime"
            if local_run:
                if (payload.get("allow_local_run") is not True or payload.get("source_type")!="local" or
                    payload.get("source_id") or _picked_root(project_id,user.pk,payload) is None):
                    return {"ok":False,"error":"请在本机选择项目文件夹并确认授权运行项目代码"},403
            root,source,meta=_source(project,payload,user.pk)
            if local_run:
                selected=_picked_root(project_id,user.pk,payload)
                if selected is None or not root.is_relative_to(selected):
                    return {"ok":False,"error":"本机项目目录选择已失效，请重新选择"},403
                # Detect the actual npm frontend subdir when the root is not an npm project.
                target=root
                if not (target/"package.json").is_file() and (root/"frontend"/"package.json").is_file():
                    target=(root/"frontend").resolve()
                if not target.is_relative_to(selected):
                    return {"ok":False,"error":"前端目录超出已选项目范围"},403
                result,status=_request("/runtime-previews/local",{"owner":owner,"root":str(target),"confirm":True,
                    "source_id":source.pk,"commit":meta.get("commit_sha") or ""})
                if result.get("ok"):
                    result.update(launch_mode="local_runtime",note="正在使用本机 Node/npm 运行被测项目；就绪仅代表服务已响应，不代表业务验收通过。")
                return result,status
            with tempfile.TemporaryDirectory(prefix="platform-source-preview-") as temp:
                static=_static(root)
                mode="existing_static"
                if static is None:
                    static=_build(root,temp,payload.get("allow_build") is True);mode="isolated_npm_build"
                result,status=_request("/runtime-previews",{"owner":owner,"files":_files(static),
                    "source_id":source.pk,"commit":meta.get("commit_sha") or ""})
                if result.get("ok"):
                    result.update(source_id=source.pk,commit=meta.get("commit_sha") or "",launch_mode=mode,
                        backend_connected=False,note="已启动独立静态前端。需独立后端/API的产品应配置完整测试环境；不把静态预览等同全栈启动。")
        else:raise ValueError("未知预览命令")
        return result,status
    except (ValueError,TypeError,OSError,subprocess.SubprocessError) as exc:
        return {"ok":False,"error":str(exc)[:240]},400

@csrf_exempt
def source_preview_view(request,project_id,command="open",runtime_id=""):
    if request.method!="POST":return JsonResponse({"ok":False,"error":"仅支持POST"},status=405)
    operator=current_operator(request)
    if command=="pick-directory":
        project=Project.objects.filter(pk=project_id).first()
        if not project or not can_write_project(operator,project):
            return JsonResponse({"ok":False,"error":"无项目操作权限"},status=403)
        if not _local_picker_request(request):
            return JsonResponse({"ok":False,"error":"只能在本机桌面运行的 Platform 中选择文件夹；远程部署请使用授权的服务端路径"},status=403)
        if not _PICKER_LOCK.acquire(blocking=False):
            return JsonResponse({"ok":False,"error":"已有文件夹选择窗口，请先完成或取消选择"},status=409)
        try:
            root=_choose_directory()
            if root is None:
                return JsonResponse({"ok":True,"cancelled":True})
            token=secrets.token_urlsafe(32)
            cache.set(_DIRECTORY_GRANT_PREFIX+token,{"project":project_id,"operator":operator.pk,"path":str(root)},timeout=_DIRECTORY_GRANT_TTL)
            return JsonResponse({"ok":True,"path":str(root),"directory_grant":token})
        except ValueError as exc:
            return JsonResponse({"ok":False,"error":str(exc)},status=400)
        finally:
            _PICKER_LOCK.release()
    payload=parse_body(request)
    if command=="open" and payload.get("launch_mode")=="local_runtime" and not _local_picker_request(request):
        return JsonResponse({"ok":False,"error":"本机运行必须从本机 Platform 界面确认"},status=403)
    result,status=source_preview_command(project_id,operator.pk,command,runtime_id,payload)
    return JsonResponse(result,status=status)
