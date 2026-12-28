"""Exercise a fresh built platform and two local applications with Chromium. No user database."""
import argparse
import json
import mimetypes
import os
from pathlib import Path
import shutil
from socketserver import ThreadingMixIn
import sys
from tempfile import TemporaryDirectory
from threading import Thread
from time import monotonic, sleep
from wsgiref.simple_server import WSGIRequestHandler, WSGIServer, make_server

from local_apps import HERE, frozen, serve
from score import score


class Threaded(ThreadingMixIn, WSGIServer):
    daemon_threads = True


class Quiet(WSGIRequestHandler):
    def log_message(self, *args):
        pass


def platform(directory):
    backend = HERE.parents[1]
    dist = backend.parent/"frontend"/"dist"
    assert (dist/"index.html").is_file(), "请先构建前端"
    for key in list(os.environ):
        if key not in {"PATH","HOME","LANG","XDG_CACHE_HOME","PW_CHROMIUM_PATH","TMPDIR","PLAYWRIGHT_BROWSERS_PATH"}:
            del os.environ[key]
    os.environ.update(DB_ENGINE="sqlite", SQLITE_PATH=str(directory/"platform.sqlite"),
                      PLATFORM_SKIP_DOTENV="1",PLATFORM_AUTH_REQUIRED="0",DJANGO_SETTINGS_MODULE="config.settings")
    if not os.getenv("PW_CHROMIUM_PATH") and shutil.which("chromium"):
        os.environ["PW_CHROMIUM_PATH"]=shutil.which("chromium")
    sys.path.insert(0,str(backend))
    from django.core.wsgi import get_wsgi_application
    from django.core.management import call_command
    django = get_wsgi_application()
    call_command("migrate",interactive=False,verbosity=0)

    def app(env, start):
        url = env["PATH_INFO"]
        if url.startswith("/api/"):
            return django(env,start)
        path = (dist/url.lstrip("/")).resolve()
        if not path.is_relative_to(dist) or not path.is_file():
            path = dist/"index.html"
        start("200 OK",[("Content-Type",mimetypes.guess_type(path)[0] or "application/octet-stream")])
        return [path.read_bytes()]
    return app


def connect(page, base, name, source):
    project = page.request.post(base+"/api/projects/",data={"key":name.upper(),"name":"隔离验收 · "+name})
    assert project.status == 201, project.status
    pid = project.json()["id"]
    root = f"{base}/api/projects/{pid}"
    page.add_init_script(f"localStorage.setItem('platform_current_project','{pid}')")
    page.goto(f"{base}/test-mgmt/{pid}/requirements")
    page.get_by_test_id("tm-dual-mining-btn").click()
    page.get_by_test_id("mining-add-source-btn").click()
    page.locator('[data-testid=src-local-path] input, input[data-testid=src-local-path]').first.fill(str(source))
    with page.expect_response(lambda r: r.url==root+"/repo-sources" and r.request.method=="POST") as received:
        page.get_by_test_id("src-save-btn").click()
    assert received.value.ok
    assert not page.request.get(root+"/requirements/").json()["requirements"]
    return root


def check_selection(browser, base, output):
    from playwright.sync_api import expect
    page = browser.new_page(viewport={"width":1520,"height":1080},locale="zh-CN")
    try:
        with TemporaryDirectory() as tmp:
            source = Path(tmp)
            (source/"main.py").write_text("".join(
                f'@app.get("/api/group/row{i}")\ndef case{i}():\n    return {{}}\n' for i in range(35)))
            root = connect(page,base,"pagination",source)
            with page.expect_response(root+"/requirements/mine") as created:
                page.get_by_test_id("mining-start-btn").click()
            endpoint = f"{base}/api/requirements/mining-runs/{created.value.json()['id']}"
            button = page.get_by_test_id("mining-apply-btn")
            button.wait_for(state="visible")
            expect(button).to_be_disabled()
            rows = page.request.get(endpoint).json()["draft_requirements"]
            assert len(rows)==35, len(rows)
            table = page.get_by_test_id("mining-drafts")
            table.locator("tbody .el-checkbox").first.click()
            expect(button).to_contain_text("已选 1 条")
            page.locator(".el-pagination:visible .btn-next").click()
            expect(table.locator("tbody .el-checkbox")).to_have_count(5)
            table.locator("tbody .el-checkbox").first.click()
            expect(button).to_contain_text("已选 2 条")
            page.screenshot(path=output/"selection.png",animations="disabled")
            with page.expect_response(endpoint+"/apply") as saved:
                button.click()
            result = saved.value.json()
            assert result["created_count"]==2
            assert set(result["code_map"])=={rows[i]["origin_key"] for i in (0,30)}
            print("跨页勾选已核对 35 项中仅选定的 2 项入库",flush=True)
            return {"candidates":35, "selected":2,"created":result["created_count"]}
    except Exception:
        page.screenshot(path=output/"selection-error.png", animations="disabled")
        raise
    finally:
        page.close()


def check(browser, base, name, output):
    page = browser.new_page(viewport={"width":1520,"height":1080},locale="zh-CN",reduced_motion="reduce")
    page.set_default_timeout(20000)
    errors = []
    page.on("pageerror", lambda e:errors.append(str(e)))
    def shot(step):
        page.wait_for_timeout(450)
        page.screenshot(path=output/f"{name}-{step}.png", animations="disabled")
    try:
        root = connect(page, base, name, HERE/name)
        with serve(name) as (url,log):
            page.locator('[data-testid=mining-runtime-url] input, input[data-testid=mining-runtime-url]').first.fill(url)
            with page.expect_response(root+"/requirements/mine") as created:
                page.get_by_test_id("mining-start-btn").click()
            assert created.value.status == 201, created.value.status
            run_id = created.value.json()["id"]
            endpoint = f"{base}/api/requirements/mining-runs/{run_id}"
            deadline = monotonic()+115
            while monotonic()<deadline:
                data = page.request.get(endpoint).json()
                if data["status"] not in ("pending","running"):
                    break
                sleep(.7)
            assert data["status"]=="done", (data["stage"],data.get("error"))
            assert all(method=="GET" for method,path in log),log
            assert ("GET","/api/query") in log,log
        assert data["stack_profile"]["mode"]=="rule"
        stats = data["stats"]
        facts = data["cross_verify_report"]["fact_index"]
        result = score(name,data["draft_requirements"])
        result.update(pages=stats["runtime_pages"],requests=stats["runtime_network"],
                      transitions=stats["runtime_transitions"],facts=len(facts["facts"]),unlinked=facts["unlinked"])
        print(name,result,flush=True)
        assert not result["missing"] and stats["runtime_pages"]>=2 and stats["runtime_transitions"]>0
        assert any(f["kind"]=="状态观察" and len(set(f["ref"].split(" → ")))==2 and f.get("operation")=="GET /api/query" and f["links"] for f in facts["facts"])
        assert all(d["methods"]==["GET"] for d in data["draft_requirements"] if any(
            ev["source_type"]=="runtime_api" for ev in d["evidences"]))
        page.get_by_test_id("mining-apply-btn").wait_for(state="visible")
        page.get_by_role("tab",name="证据与缺口").click()
        page.get_by_placeholder("搜索证据编号、文件、方法或动作").fill("/api/query")
        page.get_by_text("状态观察",exact=True).first.wait_for()
        page.get_by_text("源码分支",exact=True).first.wait_for()
        shot("facts")
        page.get_by_role("tab",name="4. 需求预览与完整 PRD").click()
        page.get_by_text("需求条目清单",exact=False).first.click()
        apply_btn = page.get_by_test_id("mining-apply-btn")
        assert apply_btn.is_disabled()
        page.get_by_test_id("mining-drafts").locator("thead .el-checkbox").click()
        from playwright.sync_api import expect
        expect(apply_btn).to_be_enabled()
        shot("drafts")
        with page.expect_response(endpoint+"/apply") as response:
            page.get_by_test_id("mining-apply-btn").click()
        applied=response.value.json()
        assert applied["created_count"]==len(data["draft_requirements"]) and not applied["archived_count"]
        req = applied["created"][0]
        page.goto(f"{base}/requirement/{req['id']}")
        page.locator(".manual input").first.fill("独立核对输入边界及可见结果")
        with page.expect_response(lambda r: r.url==root+"/testcases/" and r.request.method=="POST") as linked:
            page.locator(".manual button").click()
        assert linked.value.ok
        case = linked.value.json()
        page.locator(".linklist").first.wait_for()
        acceptance = page.get_by_test_id("review-acceptance").locator("textarea").or_(
            page.locator("textarea[data-testid=review-acceptance]")).first
        expect(acceptance).to_have_value("")
        decision = "隔离评审约定：变更输入后重新查询，不能显示上一次请求的数据。"
        detail_url = f"{base}/api/requirements/{req['id']}"
        acceptance.fill(decision)
        with page.expect_response(detail_url+"/upgrade") as reviewed:
            page.get_by_test_id("review-publish").click()
        assert reviewed.value.ok and reviewed.value.json()["version"]==2
        page.get_by_text("v2",exact=True).first.wait_for()
        page.get_by_role("button", name="归档本条需求").scroll_into_view_if_needed()
        shot("review")
        page.get_by_role("button", name="归档本条需求").click()
        confirm = page.get_by_role("button", name="确认归档", exact=True)
        assert confirm.is_disabled()
        page.get_by_label("归档原因").fill("仅在临时库演练逐条复核")
        page.get_by_label("证据引用").fill("review-"+req["code"])
        page.get_by_text("已核对依据，确认归档",exact=False).click()
        shot("archive")
        req_url = f"{base}/api/requirements/{req['id']}"
        with page.expect_response(req_url+"/archive") as archived:
            confirm.click()
        assert archived.value.ok and archived.value.json()["status"]=="archived"
        page.get_by_role("button", name="归档本条需求").wait_for(state="hidden")
        detail = page.request.get(req_url+"/").json()
        assert detail["status"]=="archived"
        assert len(detail["testcases"])==1 and detail["testcases"][0]["id"]==case["id"]
        assert detail["testcases"][0]["linked_requirement_version"]==1
        assert detail["versions"][0]["acceptance_criteria"]==decision
        assert detail["versions"][1]["source"]=="mined" and detail["versions"][1]["evidence_refs"]
        result["reviewed_version"]=2
        result["archived_with_case"]=1
        assert not errors,errors
        result["created"]=applied["created_count"]
        return result
    except Exception:
        shot("error")
        raise
    finally:
        page.close()


def main():
    from playwright.sync_api import sync_playwright
    parser = argparse.ArgumentParser()
    parser.add_argument("output",type=Path)
    parser.add_argument("--selection-only",action="store_true")
    args = parser.parse_args()
    output = args.output
    output.mkdir(exist_ok=True,parents=True)
    frozen()
    with TemporaryDirectory() as tmp, make_server("127.0.0.1",0,platform(Path(tmp)),Threaded,Quiet) as server:
        base = f"http://127.0.0.1:{server.server_port}"
        Thread(target=server.serve_forever,daemon=True).start()
        try:
            with sync_playwright() as pw:
                browser = pw.chromium.launch(executable_path=os.getenv("PW_CHROMIUM_PATH"))
                try:
                    report = {"pagination":check_selection(browser,base,output)}
                    if not args.selection_only:
                        report.update({name:check(browser,base,name,output) for name in ("editor","greenhouse")})
                finally:
                    browser.close()
            if not args.selection_only:
                from apps.projects.models import Project
                from apps.requirements_mgmt.models import RequirementReverseJob
                from apps.requirements_mgmt.reverse import _crawl
                with serve("editor") as (url,log):
                    job = RequirementReverseJob.objects.create(project=Project.objects.get(key="EDITOR"),
                                                              base_url=url,code_path=str(HERE/"editor"))
                    views, note = _crawl(job,"","")
                    assert not note,note
                    assert len(views)==2 and "GET /api/query" in str(views[0]["api_calls"])
                    assert all(method=="GET" for method,_ in log)
                    report["reverse_runtime"]={"states":len(views),"writes":0}
            (output/"results.json").write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n")
        finally:
            server.shutdown()


if __name__=="__main__":
    main()
