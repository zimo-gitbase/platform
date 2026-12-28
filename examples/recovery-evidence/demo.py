"""Drive the platform's real UI against a disposable ticket office and offline warehouse traces. No service credentials required."""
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
        project = page.request.post(base+"/api/projects/",data={"key":"TICKET","name":"末票争抢与退款核对"})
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
            page.get_by_label("隔离应用").select_option("walk-recovery")
            with page.expect_response(lambda r:r.url==root+"/flows" and r.request.method=="POST",timeout=120000) as created:
                button("开始探索").click()
            assert created.value.ok,created.value.status
            initial = created.value.json()
            trace = initial["traces"][0]
            assert len(initial["traces"])==4
            assert "退款服务不可用" not in trace["proposal"]["verification"]
            table = page.get_by_role("table",name="补偿检查点")
            expect(table).to_contain_text("8400")
            page.get_by_role("button",name="消费端持续离线").click()
            expect(table).to_contain_text("消费端离线")
            page.get_by_role("button",name="确认丢失后重投").click()
            expect(table).to_contain_text("8400")

            def select_field(label, text):
                page.get_by_label(label,exact=True).select_option(label=text)

            def check(study):
                with page.expect_response(root+f"/flows/{study['id']}/window") as got:
                    button("核对时序").click()
                assert got.value.ok
                return got.value.json()

            review = json.loads((HERE/"decision.json").read_text())
            select_field("观察字段","数据库 · 退款分 · 整数")
            expect(page.get_by_label("每步预期")).to_have_value("")
            page.get_by_label("每步预期").fill(str(review["rules"][0][2]))
            study = check(initial)
            assert [r["status"] for r in study["timeline"]["history"][0]["rows"]]==["relapse","stable","late","absent"]
            expect(page.get_by_text("符合后偏离",exact=True)).to_be_visible()
            page.reload()
            expect(page.get_by_text("符合后偏离",exact=True)).to_be_visible()
            page.set_viewport_size({"width":1580,"height":1700})
            shot("timeline")
            page.set_viewport_size({"width":1580,"height":1120})
            with page.expect_download() as download:
                button("导出探索记录").click()
            download.value.save_as(output/"timeline.json")
            assert json.loads((output/"timeline.json").read_text())==study
            button("查看流程与风险 →").click()
            expect(page.get_by_role("table",name="逐步观察")).to_contain_text("8400")
            page.get_by_role("link",name="复核本条路径").click()
            expect(page.get_by_text("第 4 步累计退款 的记录互相矛盾")).to_be_visible()
            shot("conflict")
            with page.expect_response(root+f"/behavior-reviews/{trace['point']}/questions") as questions:
                button("建议澄清问题").click()
            assert questions.value.json()["source"]=="rule"
            expect(page.locator(".suggestions")).to_contain_text("离线规则")
            page.get_by_role("tab",name="评审与验收").click()
            expect(page.locator(".path-assertion")).to_have_count(0)
            for key, value in review.items():
                if key != "rules":
                    field = page.get_by_role("textbox",name=key,exact=True)
                    expect(field).to_have_value("")
                    field.fill(value)
            add = button("加入第 3–4 步断言 · db.refunded = 4200")
            add.click()
            expect(page.locator(".path-assertion")).to_have_count(2)
            add.click()
            expect(page.locator(".path-assertion")).to_have_count(2)
            for i, field, value in review["rules"][2:]:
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
            assert [d["field"] for d in failed["flow"]["differences"]]==["db.refunded","db.refunds","db.net"]
            bug = failed["defect"]
            page.goto(base+f"/defect/{bug['id']}")
            expect(page.locator("h1").first).to_contain_text("确认丢失和重投都不得改变累计退款")
            page.locator("summary").filter(has_text=f"结果 #{failed['result_id']}").click()
            expect(page.locator(".difference")).to_contain_text("db.refunded")
            page.locator(".flow-evidence summary").first.click()
            expect(page.locator(".flow-evidence")).to_contain_text("入账未确认")
            page.locator(".difference").evaluate("el=>el.scrollIntoView({block:'center'})")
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
            expect(page.get_by_text("符合后偏离",exact=True)).to_be_visible()
            with page.expect_response(lambda r:r.url==root+"/flows" and r.request.method=="POST") as imported:
                page.get_by_label("脱敏轨迹文件").set_input_files(HERE/"warehouse.json")
            assert imported.value.ok
            expect(page.locator(".scenario")).to_have_count(4)
            page.get_by_role("tab",name="恢复时序").click()
            select_field("观察字段","数据库 · 累计出库 · 整数")
            select_field("核对方式","另一字段")
            select_field("对照字段","响应 · 累计出库")
            page.get_by_label("起始步骤").fill("2")
            page.get_by_label("结束步骤").fill("3")
            offline = check(imported.value.json())
            expect(page.get_by_text("证据不足",exact=True)).to_have_count(2)
            expect(page.get_by_text("符合后偏离",exact=True)).to_be_visible()
            shot("warehouse")

            # A pending receipt on the existing ticket journey must remain inconclusive.
            button("自主探索").click()
            page.get_by_label("隔离应用").select_option("walk-tickets")
            page.get_by_label("路径上限").fill("1")
            with page.expect_response(lambda r:r.url==root+"/flows" and r.request.method=="POST", timeout=120000) as existing:
                button("开始探索").click()
            assert existing.value.ok
            expect(page.locator(".scenario")).to_have_count(1)
            page.get_by_role("tab",name="恢复时序").click()
            select_field("观察字段","数据库 · 实际退款合计（分） · 整数")
            select_field("核对方式","另一字段")
            select_field("对照字段","刷新后 · 回执金额（分）")
            page.get_by_label("起始步骤").fill("3")
            page.get_by_label("结束步骤").fill("4")
            previous = check(existing.value.json())
            row, = previous["timeline"]["history"][0]["rows"]
            assert row["status"]=="unknown" and [item["match"] for item in row["samples"]]==[None,False]
            expect(page.get_by_text("证据不足",exact=True)).to_be_visible()
            expect(page.locator(".samples")).to_contain_text("回执丢失")
            shot("pending")
            with page.expect_download() as exported:
                button("导出探索记录").click()
            exported.value.save_as(output/"pending.json")
            assert json.loads((output/"pending.json").read_text())==previous
            assert not errors,errors
            assert page.request.get(root+"/report/").json()["executions"]==report["executions"]
            acceptance={"entry":f"/flow-lab/{pid}?study={study['id']}","decision":decision,
                "failure_run":observed,"corrected_run":fixed,"formal":report["executions"],
                "defects":report["counts"]["defects"],"page_errors":errors,
                "questions":questions.value.json(),"offline":offline["timeline"]["history"][0]}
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
        args.output.mkdir(exist_ok=True,parents=True)
        server = stack.enter_context(make_server("127.0.0.1",args.port,app,local.LocalServer,local.QuietHandler))
        exercise(local.start(stack,server),args.output)
        if args.keep:
            try:
                threading.Event().wait()
            except KeyboardInterrupt:
                pass


if __name__=="__main__":
    main()
