"""Drive the platform's real UI against two disposable applications. No service credentials required."""
import argparse
import importlib.util
import json
import os
import shutil
import tempfile
import threading
from contextlib import ExitStack
from pathlib import Path
from wsgiref.simple_server import make_server

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("local_demo", HERE.parent / "seat-review/demo.py")
local = importlib.util.module_from_spec(spec)
spec.loader.exec_module(local)


def exercise(base, output):
    from playwright.sync_api import sync_playwright, expect
    output.mkdir(exist_ok=True, parents=True)
    expect.set_options(timeout=30000)
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=os.environ.get("CHROMIUM_PATH") or shutil.which("chromium"))
        page = browser.new_page(viewport={"width":1580,"height":1120},locale="zh-CN",reduced_motion="reduce")
        errors = []
        page.on("pageerror",lambda e:errors.append(str(e)))
        page.set_default_timeout(45000)
        project = page.request.post(base+"/api/projects/",data={"key":"PATHS","name":"跨页面路径复核"})
        assert project.status == 201
        pid = project.json()["id"]
        page.add_init_script(f"localStorage.setItem('platform_current_project','{pid}')")
        root = base + f"/api/projects/{pid}"

        def button(name):
            return page.get_by_role("button", name=name, exact=True)

        def shot(name):
            page.evaluate("""async () => {
                await document.fonts.ready
                await new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)))
                await Promise.all(document.getAnimations().filter(a =>
                  Number.isFinite(a.effect.getTiming().iterations)).map(a=>a.finished.catch(()=>{})))
            }""")
            page.screenshot(path=output/(name+".png"), animations="disabled")
            print(name, flush=True)

        def collect(adapter, depth, limit):
            button("自主探索").click()
            page.get_by_label("隔离应用").select_option(adapter)
            page.get_by_label("探索深度").fill(str(depth))
            page.get_by_label("路径上限").fill(str(limit))
            with page.expect_response(lambda r:r.url==root+"/flows" and r.request.method=="POST",timeout=240000) as got:
                button("开始探索").click()
            assert got.value.ok, got.value.status
            data = got.value.json()
            expect(page.get_by_role("table",name="状态路径")).to_be_visible()
            return data

        def execute(plan):
            with page.expect_response(base+f"/api/plans/{plan}/run",timeout=100000) as response:
                button("批量执行").click()
            assert response.value.ok, response.value.status
            return response.value.json()

        try:
            page.goto(base+f"/test-mgmt/{pid}/requirements")
            button("流程验证").click()
            expect(page.get_by_text("从可重复的操作开始")).to_be_visible()
            data = collect("walk-library",3,14)
            assert not any("确认归还" in t["title"] for t in data["traces"])
            expect(page.get_by_text("角色差异",exact=True)).to_be_visible()
            gap = page.locator("article").filter(has_text="确认归还")
            expect(gap).to_contain_text("深度上限")
            shot("map")
            with page.expect_response(root+f"/flows/{data['id']}/expand",timeout=90000) as got:
                gap.get_by_role("button",name="继续探索").click()
            assert got.value.ok
            study = got.value.json()
            trace = study["traces"][-1]
            assert study["sources"] and all(s["ref"].startswith("library.py:") for s in study["sources"])
            assert trace["assessment"]["classification"]=="conflict"
            assert len(study["traces"])==len(data["traces"])+1
            expect(page.get_by_role("table",name="逐步观察")).to_contain_text("刷新后 · 借用中")
            shot("layers")
            with page.expect_download() as download:
                button("导出探索记录").click()
            download.value.save_as(output/"library.json")
            assert json.loads((output/"library.json").read_text())==study
            button("返回状态地图").click()
            expect(page.get_by_text("刷新后变化",exact=True)).to_be_visible()
            shot("findings")
            page.locator("article").filter(has_text="刷新后变化").get_by_role("button").click()
            page.get_by_role("link",name="复核本条路径").click()
            expect(page.get_by_text("step4.state 的记录互相矛盾")).to_be_visible()
            page.get_by_role("tab",name="评审与验收").click()
            expect(page.locator(".path-assertion")).to_have_count(0)
            review = json.loads((HERE/"decision.json").read_text())
            for key, value in review.items():
                if key != "rules":
                    field = page.get_by_role("textbox",name=key,exact=True)
                    expect(field).to_have_value("")
                    field.fill(value)
            for i, field, value in review["rules"]:
                button("新增路径断言").click()
                editor = page.locator(".path-assertion").last
                editor.get_by_label("步骤和字段").select_option(f"{i}|{field}")
                editor.get_by_label("路径预期").fill(str(value))
            url = root+f"/behavior-reviews/{trace['point']}"
            with page.expect_response(url) as saved:
                button("保存草稿").click()
            assert saved.value.ok
            page.reload()
            page.get_by_role("tab",name="评审与验收").click()
            expect(page.locator(".path-assertion")).to_have_count(len(review["rules"]))
            button("确认并生成用例与计划").scroll_into_view_if_needed()
            shot("approval")
            with page.expect_response(url+"/publish") as response:
                button("确认并生成用例与计划").click()
            assert response.value.ok, response.value.status
            decision = response.value.json()
            plan = decision["plan_id"]
            page.get_by_role("link",name=f"运行冻结计划 #{plan}").click()
            expect(page.get_by_role("combobox",name="路径重放版本")).to_be_attached()
            observed = execute(plan)
            assert observed["failed"]==1, str(observed)[:500]
            failed = observed["details"][0]
            assert [d["field"] for d in failed["flow"]["differences"]]==["db.state","reload.state"]
            bug = failed["defect"]
            page.goto(base+f"/defect/{bug['id']}")
            page.locator("summary").filter(has_text=f"结果 #{failed['result_id']}").click()
            expect(page.locator(".difference")).to_contain_text("reload.state")
            page.locator(".flow-evidence summary").click()
            shot("defect")
            page.get_by_role("link",name=f"按原计划复跑 #{plan}").click()
            page.locator(".el-select").filter(has=page.get_by_role("combobox",name="路径重放版本")).click()
            page.get_by_role("option",name="修正版").click()
            fixed = execute(plan)
            assert fixed["passed"]==1 and fixed["details"][0]["flow"]["rules"]==failed["flow"]["rules"]
            page.locator(".caseitem .ctitle").first.click()
            page.locator(".create-row input").fill("器材归还 · 手动重建")
            with page.expect_response(lambda r:r.url==root+"/plans/" and r.request.method=="POST") as built:
                button("创建计划").click()
            assert built.value.status==201
            rebuilt = built.value.json()
            assert rebuilt["snapshot"]["journey"]==study["id"] and rebuilt["plan_id"]!=plan
            expect(page.locator(".side .panel").first).to_contain_text("器材归还 · 手动重建")
            expect(page.locator(".side .panel").first).to_contain_text("探索时版本")
            expect(page.get_by_role("link",name="查看状态地图")).to_have_attribute(
                "href", f"/flow-lab/{pid}?study={study['id']}")
            shot("rebuilt")
            page.goto(base+f"/report/{pid}")
            expect(page.get_by_text("最近执行结果",exact=True)).to_be_attached()
            report = page.request.get(root+"/report/").json()
            assert report["executions"]["total"]==2 and report["counts"]["defects"]==1
            assert not report["flaky_cases"]
            shot("report")
            # Use a different product through the same visible entry and the same discovery algorithm.
            page.goto(base+f"/flow-lab/{pid}?study={study['id']}")
            expect(page.get_by_role("table",name="状态路径")).to_be_visible()
            second = collect("walk-orders",4,14)
            expect(page.get_by_role("table",name="状态路径")).to_contain_text("提交订单")
            assert second["adapter"]=="walk-orders" and len(second["traces"])==14
            with page.expect_download() as download:
                button("导出探索记录").click()
            download.value.save_as(output/"orders.json")
            assert json.loads((output/"orders.json").read_text())==second
            shot("orders")
            with page.expect_response(lambda r:r.url==root+"/flows" and r.request.method=="POST") as imported:
                page.get_by_label("脱敏轨迹文件").set_input_files(HERE/"document-traces.json")
            assert imported.value.ok
            document = imported.value.json()
            expect(page.locator(".scenario")).to_have_count(2)
            page.get_by_role("tab",name="状态地图").click()
            expect(page.get_by_text("失败后变更",exact=True)).to_be_visible()
            assert {r["action"] for r in document["graph"]["missing"]}=={"另存副本","发布"}
            shot("documents")
            with page.expect_response(root+f"/flows/{document['id']}/hypothesis") as candidate:
                page.locator("article").filter(has_text="另存副本").get_by_role("button").click()
            assert candidate.value.ok
            point_id = candidate.value.json()["id"]
            expect(page.locator(".sheet h2")).to_contain_text("另存副本")
            hypothesis = page.request.get(root+f"/behavior-reviews/{point_id}").json()
            assert hypothesis["assessment"]["classification"]=="hypothesis" and not hypothesis["assessment"]["facts"]
            assert page.request.get(root+"/report/").json()["executions"]==report["executions"]
            assert not errors, errors
            acceptance={"entry":f"/flow-lab/{pid}?study={study['id']}","initial":len(data["traces"]),
                        "expanded":len(study["traces"]),"orders":len(second["traces"]),
                        "decision":decision, "failure_run":observed, "corrected_run":fixed,
                        "formal":report["executions"],"defects":report["counts"]["defects"],"page_errors":errors,
                        "rebuilt_plan":rebuilt, "offline_import":document["graph"], "hypothesis":hypothesis}
            (output/"acceptance.json").write_text(json.dumps(acceptance,ensure_ascii=False,indent=2)+"\n")
            print("验收通过",base+acceptance["entry"],flush=True)
        except Exception:
            print("页面错误",errors,flush=True)
            shot("diagnostic")
            raise
        finally:
            browser.close()


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--output",type=Path,required=True)
    cli.add_argument("--port",type=int,default=0)
    cli.add_argument("--keep",action="store_true")
    args = cli.parse_args()
    if not (local.FRONTEND/"index.html").exists():
        raise SystemExit("请先构建 frontend")
    with tempfile.TemporaryDirectory(prefix="path-demo-") as folder, ExitStack() as stack:
        app = local.make_application(Path(folder)/"study.sqlite3")
        server = stack.enter_context(make_server("127.0.0.1",args.port,app,local.LocalServer,local.QuietHandler))
        exercise(local.start(stack,server),args.output)
        if args.keep:
            try:
                threading.Event().wait()
            except KeyboardInterrupt:
                pass


if __name__=="__main__":
    main()
