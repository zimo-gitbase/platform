"""Drive the platform's real UI against a disposable museum and offline traces. No service credentials required."""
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
        project = page.request.post(base+"/api/projects/",data={"key":"PATHS","name":"表单预约与凭证核对"})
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

        def execute(plan):
            with page.expect_response(base+f"/api/plans/{plan}/run",timeout=100000) as response:
                button("批量执行").click()
            assert response.value.ok, response.value.status
            return response.value.json()

        try:
            page.goto(base+f"/test-mgmt/{pid}/requirements")
            button("流程验证").click()
            expect(page.get_by_text("从可重复的操作开始")).to_be_visible()

            button("自主探索").click()
            page.get_by_label("隔离应用").select_option("walk-museum")
            page.get_by_label("路径上限").fill("24")
            with page.expect_response(lambda r:r.url==root+"/flows" and r.request.method=="POST",timeout=240000) as created:
                button("开始探索").click()
            assert created.value.ok, created.value.status
            initial = created.value.json()
            expect(page.get_by_text("浏览器拦截 · 3 次")).to_be_visible()
            assert len(initial["traces"])==21 and initial["exploration"]["remaining"]==0

            def compare(study, left, right, outcome, suggestion=None):
                if suggestion:
                    button(suggestion).click()
                    expect(page.get_by_label("字段 A")).to_have_value(left)
                    expect(page.get_by_label("字段 B")).to_have_value(right)
                    expect(page.get_by_label("响应范围")).to_have_value(outcome)
                else:
                    page.get_by_label("响应范围").select_option(outcome)
                    page.get_by_label("字段 A").select_option(left)
                    page.get_by_label("字段 B").select_option(right)
                with page.expect_response(root+f"/flows/{study['id']}/challenge") as got:
                    button("查找反例").click()
                assert got.value.ok
                return got.value.json()

            shot("conditions")
            study = compare(initial,"first_ui.人数","db.人数","success","确认预约 · 首步页面 · 人数 与 末步数据 · 人数 · 2 处")
            result, = study["comparisons"]["history"]
            bad = result["counterexamples"][0]
            assert bad["control"]["control"]==4 and bad["control"]["counter"]==5
            trace = next(t for t in study["traces"] if t["key"]==bad["key"])
            expect(page.locator(".violation")).to_have_count(2)
            page.reload()
            expect(page.locator(".violation")).to_have_count(2)
            shot("counterexamples")
            with page.expect_download() as download:
                button("导出探索记录").click()
            download.value.save_as(output/"forms.json")
            assert json.loads((output/"forms.json").read_text())==study
            page.locator(".violation").first.get_by_role("button").first.click()
            expect(page.get_by_role("table",name="逐步观察")).to_contain_text("人数 4")
            button("返回反例检索").click()
            page.locator(".violation").first.get_by_role("button").last.click()
            expect(page.get_by_role("table",name="逐步观察")).to_contain_text("刷新后 4")
            shot("evidence")
            page.get_by_role("link",name="复核本条路径").click()
            expect(page.get_by_text("预约人数 的记录互相矛盾")).to_be_visible()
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
            assert [d["field"] for d in failed["flow"]["differences"]]==["ui.人数","db.人数","reload.人数"]
            bug = failed["defect"]
            page.goto(base+f"/defect/{bug['id']}")
            page.locator("summary").filter(has_text=f"结果 #{failed['result_id']}").click()
            expect(page.locator(".difference")).to_contain_text("reload.人数")
            page.locator(".flow-evidence summary").click()
            shot("defect")
            page.get_by_role("link",name=f"按原计划复跑 #{plan}").click()
            page.locator(".el-select").filter(has=page.get_by_role("combobox",name="路径重放版本")).click()
            page.get_by_role("option",name="修正版").click()
            fixed = execute(plan)
            assert fixed["passed"]==1 and fixed["details"][0]["flow"]["rules"]==failed["flow"]["rules"]
            page.goto(base+f"/report/{pid}")
            expect(page.get_by_text("最近执行结果",exact=True)).to_be_attached()
            report = page.request.get(root+"/report/").json()
            assert report["executions"]["total"]==2 and report["counts"]["defects"]==1
            assert not report["flaky_cases"]
            shot("report")

            page.goto(base+f"/flow-lab/{pid}?study={study['id']}")
            expect(page.locator(".violation")).to_have_count(2)
            with page.expect_response(lambda r:r.url==root+"/flows" and r.request.method=="POST") as imported:
                page.get_by_label("脱敏轨迹文件").set_input_files(HERE/"refunds.json")
            assert imported.value.ok
            expect(page.locator(".scenario")).to_have_count(3)
            page.get_by_role("tab",name="反例检索").click()
            offline = compare(imported.value.json(),"before.数量","db.数量","rejected")
            expect(page.locator(".violation")).to_have_count(1)
            expect(page.locator(".incomplete")).to_contain_text("缺少字段或类型不同")
            shot("refunds")
            with page.expect_response(lambda r:r.url==root+"/flows" and r.request.method=="POST") as seats:
                page.get_by_label("脱敏轨迹文件").set_input_files(output/"seats.json")
            assert seats.value.ok
            expect(page.locator(".scenario")).to_have_count(2)
            expect(page.get_by_role("table",name="逐步观察")).to_contain_text("未读库 · 未知")
            page.get_by_role("tab",name="反例检索").click()
            public = compare(seats.value.json(),"api.state","ui.state","success")
            finding, = public["comparisons"]["history"][0]["counterexamples"]
            assert not finding["control"] and finding["key"]=="full"
            expect(page.locator(".violation")).to_have_count(1)
            shot("seats")
            assert not errors,errors
            assert page.request.get(root+"/report/").json()["executions"]==report["executions"]
            acceptance={"entry":f"/flow-lab/{pid}?study={study['id']}","decision":decision,
                "failure_run":observed,"corrected_run":fixed,"formal":report["executions"],
                "defects":report["counts"]["defects"],"page_errors":errors,
                "offline":offline["comparisons"]["history"][0],
                "without_storage":public["comparisons"]["history"][0]}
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
        from seat_capture import record
        args.output.mkdir(exist_ok=True,parents=True)
        record(args.output/"seats.json")
        server = stack.enter_context(make_server("127.0.0.1",args.port,app,local.LocalServer,local.QuietHandler))
        exercise(local.start(stack,server),args.output)
        if args.keep:
            try:
                threading.Event().wait()
            except KeyboardInterrupt:
                pass


if __name__=="__main__":
    main()
