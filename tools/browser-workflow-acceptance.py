"""Live platform acceptance: actual UI, Master tool dispatch and CLI use one Runner session.

Build frontend + runner first, install dependencies/CLI/playwright and set PW_CHROMIUM_PATH.
No existing project database, remote model or external target is used.
"""
import json
from concurrent.futures import ThreadPoolExecutor
import mimetypes
import os
import pathlib
import shutil
import socket
import subprocess
import sys
import time
from socketserver import ThreadingMixIn
from tempfile import TemporaryDirectory
from wsgiref.simple_server import make_server, WSGIServer, WSGIRequestHandler

ROOT=pathlib.Path(__file__).resolve().parents[1]
BACKEND=ROOT/"backend"
DIST=ROOT/"frontend/dist"
sys.path.insert(0,str(BACKEND))

class Threaded(ThreadingMixIn,WSGIServer):
    daemon_threads=True
class Quiet(WSGIRequestHandler):
    def log_message(self,*args): pass

def setup(db):
    os.environ.update(PLATFORM_PREVIEW_ROOTS=str(ROOT),DJANGO_SETTINGS_MODULE="config.settings",DB_ENGINE="sqlite",SQLITE_PATH=str(db),
        PLATFORM_AUTH_REQUIRED="0",PLATFORM_SKIP_DOTENV="1",PLATFORM_AUTOFIX="0",DJANGO_DEBUG="false",
        CLI_ANYTHING_PLATFORM_CONFIG=str(db.parent/"cli-config.json"))
def port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1",0));return sock.getsockname()[1]
def serve(db,p):
    setup(pathlib.Path(db))
    # Only this isolated test server substitutes the OS dialog result. The
    # real HTTP permission, scoped grant and Runner preview path still run.
    os.environ["PLATFORM_LOCAL_DIRECTORY_PICKER"]="1"
    picker_count=0
    def fixture_picker():
        nonlocal picker_count
        picker_count+=1
        return None if picker_count in (1,3) else (pathlib.Path(db).parent/"picked project").resolve()
    from django.core.wsgi import get_wsgi_application
    from django.core.management import call_command
    app=get_wsgi_application()
    from apps.elements import source_preview
    source_preview._choose_directory=fixture_picker
    call_command("migrate",interactive=False,verbosity=0)
    def dispatch(env,start):
        route=env["PATH_INFO"]
        if route.startswith("/api/"):return app(env,start)
        f=(DIST/route.lstrip("/")).resolve()
        if not f.is_relative_to(DIST) or not f.is_file():f=DIST/"index.html"
        start("200 OK",[("Content-Type",mimetypes.guess_type(f)[0] or "application/octet-stream")])
        return [f.read_bytes()]
    with make_server("127.0.0.1",int(p),dispatch,Threaded,Quiet) as http:http.serve_forever()
def ready(url):
    import requests
    for i in range(120):
        try:
            if requests.get(url,timeout=1).ok:return
        except requests.RequestException:pass
        time.sleep(.25)
    raise RuntimeError("Service not ready: "+url)


def assert_browser_dialog(page, expect):
    dialog = page.get_by_role("dialog", name="被测产品 · 真实浏览器")
    expect(dialog).to_be_visible(timeout=20000)
    panel = page.locator(".bw-dialog")
    expect(panel).to_have_css("display", "flex")
    # Measure rendered geometry in viewport coordinates, not the unscaled
    # CSS width. The app applies a root zoom and its sidebar has z-index:30.
    page.wait_for_function("""() => {
      const d = document.querySelector('.bw-dialog')
      if (!d || d.getAnimations().some(a => a.playState === 'running') ||
          d.closest('.el-overlay-dialog').getAnimations().some(a => a.playState === 'running')) return false
      const r = d.getBoundingClientRect()
      return r.width > 0 && r.left > 10 && r.top > 8 &&
        r.right < innerWidth - 10 && r.bottom < innerHeight - 8 &&
        Math.abs((r.left + r.right) / 2 - innerWidth / 2) < 4 &&
        Math.abs((r.top + r.bottom) / 2 - innerHeight / 2) < 4
    }""", timeout=12000)
    metrics = panel.evaluate("""d => {
      const overlay = d.closest('.el-overlay')
      const side = document.querySelector('aside.side')
      const sr = side.getBoundingClientRect()
      const hit = document.elementFromPoint(sr.left + sr.width / 2, sr.top + 30)
      const body = d.querySelector('.el-dialog__body')
      const header = d.querySelector('.el-dialog__header')
      const footer = d.querySelector('.el-dialog__footer')
      const rect = d.getBoundingClientRect()
      return {
        bodyPortal: overlay.parentElement === document.body,
        blocksSidebar: overlay.contains(hit),
        notFullscreen: !d.classList.contains('is-fullscreen'),
        bodyScrollable: getComputedStyle(body).overflowY === 'auto',
        bodyFits: body.scrollWidth <= body.clientWidth + 2,
        headerFits: header.getBoundingClientRect().top >= rect.top - 1,
        footerFits: footer.getBoundingClientRect().bottom <= rect.bottom + 1,
        closeReachable: !!d.querySelector('.el-dialog__headerbtn'),
        viewportFits: rect.left > 10 && rect.top > 8 && rect.right < innerWidth - 10 && rect.bottom < innerHeight - 8,
        centered: Math.abs((rect.left + rect.right) / 2 - innerWidth / 2) < 4 &&
                  Math.abs((rect.top + rect.bottom) / 2 - innerHeight / 2) < 4,
        width: Math.round(rect.width), height: Math.round(rect.height),
      }
    }""")
    assert all(metrics[k] for k in ("bodyPortal", "blocksSidebar", "notFullscreen",
                                  "bodyScrollable", "bodyFits", "headerFits", "footerFits", "closeReachable",
                                  "viewportFits", "centered")), metrics
    print(json.dumps({"dialog_layout": metrics, "viewport": page.viewport_size,
                      "theme": page.locator("html").get_attribute("data-theme")}, ensure_ascii=False), flush=True)
    return dialog


def main():
    import requests
    from playwright.sync_api import sync_playwright,expect
    assert (DIST/"index.html").exists()
    with TemporaryDirectory(prefix="browser-workflow-") as td:
        temp=pathlib.Path(td);db=temp/"test.sqlite";setup(db)
        picked=temp/"picked project";picked.mkdir()
        shutil.copytree(DIST,picked/"dist")
        (picked/"package.json").write_text(json.dumps({"name":"platform-managed-runtime-fixture","private":True,"scripts":{"dev":"vite"},"devDependencies":{"vite":"*"}}))
        (picked/"index.html").write_text("<title>Managed local runtime</title><h1>Managed local runtime</h1>")
        (picked/"node_modules").symlink_to(ROOT/"frontend"/"node_modules",target_is_directory=True)
        assert os.environ.get("PW_CHROMIUM_PATH"),"set PW_CHROMIUM_PATH"
        pp,rp=port(),port();base=f"http://127.0.0.1:{pp}";runner=f"http://127.0.0.1:{rp}"
        os.environ["EXECUTOR_TS_URL"]=runner;os.environ["EXECUTOR_TS_TOKEN"]="isolated-acceptance";os.environ["PLATFORM_RUNNER_LOCAL_KEY"]="a"*64
        env={**os.environ,"PORT":str(rp),"RUNNER_TOKEN":"isolated-acceptance"}
        # Existing provider config is not loaded by the acceptance run. No visual API calls.
        procs=[]
        try:
            procs.append(subprocess.Popen([sys.executable,__file__,"serve",str(db),str(pp)],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL))
            procs.append(subprocess.Popen(["node","dist/server.js"],cwd=ROOT/"runner",env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL))
            ready(base+"/api/health/");ready(runner+"/health")
            created=requests.post(base+"/api/projects/",json={"name":"独立真实浏览器验收","key":"BRLIVE"},timeout=10);created.raise_for_status()
            pid=created.json()["id"];entry=base+f"/test-mgmt/{pid}/requirements"
            import django
            django.setup()
            from apps.projects.models import Project
            from apps.aimaster.harness import MasterSession,_execute_with_gate
            owner=Project.objects.get(pk=pid).owner_id
            sess=MasterSession("acceptance",pid,"real browser workflow",operator_id=owner)
            def master(name,args):
                with ThreadPoolExecutor(max_workers=1) as pool:
                    result=pool.submit(_execute_with_gate,sess,"check",name,args).result()
                assert result.get("ok"),(name, result.get("error"), {k:result.get("event",{}).get(k) for k in ("action","status","latency_ms","error")})
                return result
            with sync_playwright() as pw,pw.chromium.launch(executable_path=os.environ["PW_CHROMIUM_PATH"]) as browser:
                page=browser.new_page(locale="zh-CN",viewport={"width":1440,"height":950})
                page.add_init_script(f"localStorage.setItem('platform_current_project','{pid}')")
                page.route("**/*", lambda r:r.continue_() if r.request.url.startswith(base) or r.request.url.startswith("data:") else r.abort())
                errors=[];page.on("pageerror",lambda e:errors.append(str(e)))
                page.set_viewport_size({"width":2048,"height":1020})
                page.goto(entry)
                # The reported screenshot was a large dark window with the
                # sidebar above the browser modal. Exercise the actual trigger
                # with a simulated unavailable Runner response, as pictured.
                offline = "**/browser-sessions/list"
                page.route(offline, lambda r: r.fulfill(status=503, json={"error":"Runner 不可用或响应超时"}))
                page.get_by_test_id("tm-browser-workspace").click()
                dialog = assert_browser_dialog(page, expect)
                expect(dialog.get_by_text("Runner 不可用或响应超时",exact=True)).to_be_visible()
                page.unroute(offline)
                # Native picker is substituted at the OS boundary only.
                # The browser must go through the actual API and scoped grant.
                picker = dialog.get_by_test_id("source-preview-address")
                url = dialog.locator("[data-testid=browser-url] input,input[data-testid=browser-url]").first
                launch = dialog.get_by_test_id("source-preview-launch")
                open_browser = dialog.get_by_test_id("browser-open")
                submitted = []
                def record_submit(request):
                    if request.method == "POST" and request.url.rstrip("/").endswith(("/browser-sessions", "/source-previews")):
                        submitted.append(request.url)
                page.on("request", record_submit)
                expect(launch).to_be_disabled()
                expect(open_browser).to_be_disabled()
                expect(dialog.get_by_role("button",name="刷新会话")).to_be_enabled()
                dialog.get_by_role("button",name="刷新会话").click()
                expect(dialog.get_by_text("Runner 不可用或响应超时",exact=True)).not_to_be_visible()
                url.fill("   ")
                expect(open_browser).to_be_disabled()
                url.press("Enter")
                # First chooser cancel leaves the source empty and disabled.
                with page.expect_response("**/source-previews/pick-directory") as cancelled:
                    picker.click()
                assert cancelled.value.json()["cancelled"]
                expect(launch).to_be_disabled()
                with page.expect_response("**/source-previews/pick-directory") as chosen:
                    picker.click()
                assert chosen.value.json()["path"]==str(picked.resolve())
                expect(picker).to_contain_text("picked project")
                expect(launch).to_be_enabled()
                expect(open_browser).to_be_disabled()
                # Cancel a second selection without discarding the valid one.
                with page.expect_response("**/source-previews/pick-directory") as cancelled:
                    picker.click()
                assert cancelled.value.json()["cancelled"]
                expect(picker).to_contain_text("picked project")
                expect(launch).to_be_enabled()
                url.fill("not-a-url")
                expect(open_browser).to_be_disabled()
                expect(dialog.get_by_test_id("browser-url-hint")).to_contain_text("有效")
                url.press("Enter")
                url.fill(entry)
                expect(open_browser).to_be_enabled()
                url.clear()
                expect(open_browser).to_be_disabled()
                # GitHub and local source input are independent.
                dialog.locator(".bw-source-type").first.click()
                page.get_by_role("option",name="GitHub 仓库").click()
                source=dialog.locator("[data-testid=source-preview-address] input,input[data-testid=source-preview-address]").first
                expect(dialog.get_by_placeholder("分支（可选）")).to_be_visible()
                expect(launch).to_be_disabled()
                for invalid in ("   ","github.com/owner/repo"):
                    source.fill(invalid)
                    expect(launch).to_be_disabled()
                source.fill("https://github.com/owner/repo")
                expect(launch).to_be_enabled()
                source.clear()
                expect(launch).to_be_disabled()
                dialog.locator(".bw-source-type").first.click()
                page.get_by_role("option",name="本地目录").click()
                expect(picker).to_contain_text("picked project")
                expect(launch).to_be_enabled()
                assert not submitted, submitted
                page.remove_listener("request",record_submit)
                print("PASS folder picker API, cancellation, selected path, independent GitHub field and invalid URL", flush=True)
                dialog.locator(".el-dialog__headerbtn").click()
                expect(dialog).not_to_be_visible()
                # Verify light theme and a compact window with high app zoom.
                page.evaluate("localStorage.setItem('platform_user_zoom','1.5'); localStorage.setItem('platform_theme','light')")
                page.set_viewport_size({"width":1024,"height":720})
                page.reload()
                page.get_by_test_id("tm-browser-workspace").click()
                dialog = assert_browser_dialog(page, expect)
                page.get_by_test_id("browser-workspace-dismiss").click()
                expect(dialog).not_to_be_visible()
                # Continue the full functional workflow at the normal scale.
                page.evaluate("localStorage.setItem('platform_user_zoom','1'); localStorage.setItem('platform_theme','dark')")
                page.set_viewport_size({"width":1440,"height":950})
                page.reload()
                page.get_by_test_id("tm-browser-workspace").click()
                dialog = assert_browser_dialog(page, expect)
                page.locator("[data-testid=browser-url] input,input[data-testid=browser-url]").first.fill(entry)
                page.get_by_test_id("browser-open").click()
                screen=page.get_by_test_id("browser-screen");expect(screen).to_be_visible(timeout=40000)
                expect(page.get_by_test_id("browser-coverage")).to_contain_text("不代表完整产品覆盖")
                sid=page.get_by_test_id("browser-session-id").inner_text().strip()
                assert_browser_dialog(page, expect)
                # Closing the dialog is not closing the hosted Chromium;
                # reopening must reattach to the same actual session.
                page.get_by_test_id("browser-workspace-dismiss").click()
                expect(dialog).not_to_be_visible()
                assert master("browser_latest",{"session_id":sid})["state"]["session_id"] == sid
                page.get_by_test_id("tm-browser-workspace").click()
                expect(screen).to_be_visible(timeout=30000)
                assert page.get_by_test_id("browser-session-id").inner_text().strip() == sid
                assert_browser_dialog(page, expect)
                print("PASS modal closes/reopens without closing the real Chromium session", flush=True)
                data=master("browser_latest",{"session_id":sid})["state"]
                assert "screenshot" not in data and data["session_id"]==sid
                selected=next(c for c in data["controls"] if c["role"]=="tab" and "测试用例" in c["label"])
                before=screen.get_attribute("src")
                result=master("browser_action",{"session_id":sid,"revision":data["revision"],"action":"click","target":selected["id"]})
                state=result["state"];assert "/testcases" in state["url"],state["url"]
                page.wait_for_function("(prior) => document.querySelector('[data-testid=browser-screen]')?.getAttribute('src')!==prior",arg=before,timeout=15000)
                assert page.get_by_test_id("browser-session-id").inner_text().strip()==sid
                cli=pathlib.Path(sys.executable).parent/"cli-anything-platform"
                cmd=[str(cli),"--base-url",base,"-p",str(pid),"--json","browser","snapshot",sid]
                out=subprocess.check_output(cmd,text=True);b=json.loads(out)["state"]
                assert b["session_id"]==sid and b["revision"]==state["revision"] and b["url"]==state["url"]
                assert "interaction_trace" not in state  # source frames are local, never part of the model prompt
                step=b["interaction_trace"]["actions"][0]
                assert step["sequence"]==1 and step["handlers"] and step["after"]["revision"]==state["revision"]
                expect(page.get_by_test_id("browser-interactions")).to_contain_text("1 次控件操作")
                assert b["coverage"]["complete"] is False and b["coverage"]["observed_pages"]>=2
                assert any(e["status"]=="observed_transition" for e in b["coverage"]["entries"])
                target=next(c for c in b["controls"] if c["role"]=="tab" and "缺陷管理" in c["label"])
                page.get_by_test_id("browser-control-"+target["id"]).click()
                page.wait_for_function("() => document.querySelector('.bw-bar')?.innerText.includes('/defects')",timeout=25000)
                final=master("browser_latest",{"session_id":sid})["state"]
                assert "/defects" in final["url"] and final["session_id"]==sid
                expect(page.get_by_test_id("browser-coverage")).to_contain_text("待复核控件")
                assert final["coverage"]["complete"] is False and final["coverage"]["entries_scope"]=="current_page_only"
                observed=master("browser_modules_preview",{"session_id":sid})
                assert any("测试用例" in m["name"] for m in observed["candidates"])
                # This is an explicitly authorized, isolated acceptance run; no real user assets.
                sess.policy.granted_all=True
                saved_by_master=master("browser_modules_capture",{"session_id":sid,"revision":observed["revision"]})
                stable_ids={m["id"] for m in saved_by_master["modules"]}
                page.get_by_test_id("browser-module-preview").click()
                expect(page.get_by_test_id("browser-module-save")).to_be_visible(timeout=20000)
                page.get_by_test_id("browser-module-save").click()
                api=requests
                catalog=[]
                for _ in range(30):
                    catalog=api.get(base+f"/api/projects/{pid}/product-modules",timeout=5).json()["modules"]
                    if any("测试用例" in m["name"] for m in catalog) and any("缺陷管理" in m["name"] for m in catalog):break
                    time.sleep(.2)
                case_node=next(m for m in catalog if "测试用例" in m["name"])
                defect_node=next(m for m in catalog if "缺陷管理" in m["name"])
                assert case_node["parent_id"]==defect_node["parent_id"],catalog
                assert {m["id"] for m in catalog}==stable_ids
                print(json.dumps({"captured_tree":[{"id":m["id"],"parent_id":m["parent_id"],"name":m["name"],"kind":m["kind"]} for m in catalog]},ensure_ascii=False),flush=True)
                # Review this actual page transition through the user-facing candidate UI.
                page.get_by_test_id("source-trace").locator("summary").first.click()
                page.get_by_test_id("atomic-candidates").locator("summary").first.click()
                page.get_by_test_id("atoms-preview").click()
                expect(page.get_by_test_id("atoms-count")).to_contain_text("不代表完整需求覆盖",timeout=30000)
                item=page.get_by_test_id("atomic-candidates").locator('[data-testid^="atom-"]').first
                expect(item).to_be_visible(timeout=20000)
                item.click()
                page.get_by_test_id("atoms-save").click()
                page.locator('.el-message-box__btns .el-button--primary').click()
                expect(page.get_by_test_id("atoms-saved")).to_contain_text("新增 1 条",timeout=25000)
                from apps.requirements_mgmt.models import Requirement,RequirementReviewIssue
                with ThreadPoolExecutor(max_workers=1) as pool:
                    counts=pool.submit(lambda:(Requirement.objects.filter(project_id=pid,module_node__isnull=False,origin_key__startswith="atom:").count(),
                        RequirementReviewIssue.objects.filter(requirement__project_id=pid,status="open").count())).result()
                assert counts==(1,1),counts
                assert not errors, errors
                page.get_by_test_id("browser-close").click()
                expect(screen).not_to_be_visible(timeout=20000)
                assert not master("browser_list",{})["sessions"]
                # Launch the actual built Platform frontend from its repository directory.
                # Static preview does not pretend that it has the backend from the prior check.
                # Pick a directory intentionally outside PLATFORM_PREVIEW_ROOTS.
                with page.expect_response("**/source-previews/pick-directory") as chosen:
                    page.get_by_test_id("source-preview-address").click()
                assert chosen.value.json()["path"]==str(picked.resolve())
                expect(page.get_by_test_id("source-preview-launch")).to_be_enabled()
                page.get_by_test_id("source-launch-mode").click()
                page.get_by_role("option",name="静态预览",exact=True).click()
                page.get_by_test_id("source-preview-launch").click()
                expect(screen).to_be_visible(timeout=45000)
                sid2=page.get_by_test_id("browser-session-id").inner_text().strip()
                preview=master("browser_latest",{"session_id":sid2})["state"]
                assert preview["source_snapshot"]["source_id"] and preview["source_snapshot"]["runtime_id"]
                assert "全自动智能测试平台" in preview["title"],preview["title"]
                assert preview["url"].startswith("http://127.0.0.1:")
                listed=master("source_preview_list",{})["previews"]
                assert any(x["runtime_id"]==preview["source_snapshot"]["runtime_id"] for x in listed)

                page.get_by_test_id("browser-close").click()
                expect(screen).not_to_be_visible(timeout=20000)
                page.get_by_test_id("source-preview-stop").click()
                # This acceptance helper runs Master in a separate Python
                # process; verify the legacy explicitly allowed source path.
                second=master("source_preview_open",{"source_type":"local","source_address":str(ROOT/"frontend")})
                launched=master("browser_open",{"url":second["url"],"runtime_id":second["runtime_id"]})["state"]
                assert launched["source_snapshot"]["runtime_id"]==second["runtime_id"]
                assert "全自动智能测试平台" in launched["title"]
                master("browser_close",{"session_id":launched["session_id"]})
                master("source_preview_close",{"runtime_id":second["runtime_id"]})
                print(json.dumps({"source_preview":"actual picked prebuilt Platform frontend outside configured roots","native_dialog_stubbed":True,"master_source_to_browser":True,"source_id":preview["source_snapshot"]["source_id"],"runtime_id":preview["source_snapshot"]["runtime_id"],"full_stack":False,"docker_build_verified":False},ensure_ascii=False),flush=True)
                # True startup from the selected source with the actual Vite
                # dev command, not the static dist served by Runner.
                page.get_by_test_id("source-launch-mode").click()
                page.get_by_role("option",name="本机真实运行").click()
                page.get_by_test_id("source-preview-launch").click()
                expect(page.get_by_text("运行本机被测项目",exact=True)).to_be_visible()
                page.get_by_role("button",name="启动项目",exact=True).click()
                expect(page.get_by_test_id("source-runtime-status")).to_contain_text("真实服务已就绪",timeout=55000)
                expect(screen).to_be_visible(timeout=45000)
                real_sid=page.get_by_test_id("browser-session-id").inner_text().strip()
                real_state=master("browser_latest",{"session_id":real_sid})["state"]
                assert real_state["title"]=="Managed local runtime",real_state
                real_url=real_state["url"]
                assert real_state["source_snapshot"]["source_id"] and real_state["source_snapshot"]["runtime_id"]
                assert "Managed local runtime" in requests.get(real_url,timeout=5).text
                # Scoped stop must terminate the actual server, not simply hide the entry.
                page.get_by_test_id("source-preview-stop").click()
                expect(screen).not_to_be_visible(timeout=20000)
                expect(page.get_by_test_id("source-preview-stop")).not_to_be_visible(timeout=20000)
                assert not any(x["runtime_id"]==real_state["source_snapshot"]["runtime_id"] for x in master("source_preview_list",{})["previews"])
                try:
                    requests.get(real_url,timeout=2)
                except requests.ConnectionError:pass
                else:raise AssertionError("stopped dev server still responds")
                assert (picked/"node_modules").is_symlink() and (picked/"node_modules").resolve()==(ROOT/"frontend"/"node_modules").resolve()
                assert not (picked/"package-lock.json").exists(), "existing dependency environment was modified"
                print(json.dumps({"real_local_runtime":"Vite npm dev","ready_http":True,"chromium_title":real_state["title"],"source_snapshot":True,"stopped_port":True,"existing_dependencies_reused":True},ensure_ascii=False),flush=True)
            print(json.dumps({"ok":True,"real_target":"Platform test management","shared_session":True,
                "master_clicked_testcases":True,"cli_same_revision":True,"UI_clicked_defects":True,
                "page_errors":errors,"vision_called":False},ensure_ascii=False))
        finally:
            for p in reversed(procs):
                p.terminate()
                try:p.wait(timeout=6)
                except subprocess.TimeoutExpired:p.kill()
if __name__=="__main__":
    if len(sys.argv)>1 and sys.argv[1]=="serve":serve(sys.argv[2],sys.argv[3])
    else:main()
