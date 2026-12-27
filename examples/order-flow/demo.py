"""Drive the actual built frontend, local Django and disposable order stores from a clean database."""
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
spec = importlib.util.spec_from_file_location("seat_demo", HERE.parent / "seat-review/demo.py")
demo = importlib.util.module_from_spec(spec)
spec.loader.exec_module(demo)


def exercise(base, output):
    from playwright.sync_api import sync_playwright, expect
    output.mkdir(exist_ok=True, parents=True)
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=os.environ.get("CHROMIUM_PATH") or shutil.which("chromium"))
        page = browser.new_page(locale="zh-CN",viewport={"width":1580,"height":1100},reduced_motion="reduce")
        page.set_default_timeout(35000)
        errors = []
        page.on("pageerror",lambda e:errors.append(str(e)))
        page.on("response",lambda r: print(r.status, r.url.split("/api/")[-1],flush=True)
                if "/flows" in r.url or r.status>=500 or "/run" in r.url else None)
        response = page.request.post(base+"/api/projects/",data={"key":"ORDERS","name":"订单流程验收"})
        assert response.status==201, response.status
        pid = response.json()["id"]
        page.add_init_script(f"localStorage.setItem('platform_current_project','{pid}')")
        root = f"{base}/api/projects/{pid}"
        def button(name):
            return page.get_by_role("button",name=name,exact=True)
        def shot(name):
            page.evaluate("""async () => {
                await document.fonts.ready
                await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))
                await Promise.all(document.getAnimations().filter(a =>
                  Number.isFinite(a.effect.getTiming().iterations)).map(a => a.finished.catch(() => {})))
            }""")
            page.screenshot(path=output/(name+".png"),animations="disabled")
        def report():
            return page.request.get(root+"/report/").json()
        def run():
            with page.expect_response(lambda r:r.url.endswith(f"/plans/{plan}/run"),timeout=240000) as got:
                button("批量执行").click()
            assert got.value.ok, got.value.status
            return got.value.json()
        try:
            page.goto(f"{base}/test-mgmt/{pid}/requirements")
            button("流程验证").click()
            with page.expect_response(lambda r:r.url==root+"/flows" and r.request.method=="POST",timeout=100000) as got:
                button("采集订单样例").click()
            assert got.value.ok, got.value.status
            data=got.value.json()
            sid=data["id"]
            assert len(data["traces"])==8 and all(not d["claim"] and not d["rules"] for d in data["draft"].values())
            study_url=f"{root}/flows/{sid}"
            expect(page.locator(".scenario")).to_have_count(8)
            page.locator(".scenario").filter(has_text="退款故障后重试").click()
            expect(page.get_by_role("table",name="逐步观察")).to_contain_text("503")
            shot("observations")
            button("进入独立会审").click()
            expect(page.get_by_placeholder("会审决定编号")).to_have_value("")
            with page.expect_response(study_url+"/draft") as got:
                page.get_by_label("独立会审文件").set_input_files(HERE/"decisions.json")
            assert got.value.ok, got.value.status
            expect(page.get_by_placeholder("会审决定编号")).to_have_value("ORDER-05")
            page.locator(".scenario").filter(has_text="争抢最后一件库存").click()
            expect(page.get_by_placeholder("会审决定编号")).to_have_value("ORDER-06")
            shot("review")
            button("确认全部并生成计划").click()
            with page.expect_response(study_url+"/publish") as got:
                button("确认发布").click()
            assert got.value.ok, got.value.status
            published=got.value.json()
            plan=published["plan_id"]
            button("启动故障实验").click()
            expect(page.get_by_text("检出率 100%",exact=True)).to_be_visible(timeout=480000)
            latest=page.request.get(study_url).json()
            experiment=latest["campaign"]
            assert experiment["score"]==1.0 and experiment["detected"]==5
            assert experiment["results"]["double"]["failures"]==["retry"]
            assert report()["executions"]["total"]==0 and report()["counts"]["defects"]==0
            page.get_by_role("row").filter(has_text="重复取消").get_by_role("button",name="检出").nth(1).click()
            expect(page.locator(".difference")).to_contain_text("db.refunds")
            shot("matrix")
            page.locator(".difference").evaluate("el => el.scrollIntoView({block:'center'})")
            shot("comparison")
            with page.expect_download() as download:
                button("导出证据").click()
            download.value.save_as(output/"experiment.json")
            assert json.loads((output/"experiment.json").read_text())["campaign"]==experiment
            page.get_by_role("link",name=f"运行冻结计划 #{plan}").click()
            page.locator(".el-select").filter(has=page.get_by_role("combobox",name="隔离订单版本")).click()
            page.get_by_role("option",name="重复退款版").click()
            faulty=run()
            assert (faulty["failed"],faulty["passed"],faulty["skipped"])==(1,7,0), str(faulty)[:600]
            failure=next(d for d in faulty["details"] if d["status"]=="failed")
            assert failure["flow"]["scenario"]=="retry"
            bug=failure["defect"]
            page.goto(f"{base}/defect/{bug['id']}")
            page.locator("summary").filter(has_text=f"结果 #{failure['result_id']}").click()
            expect(page.locator(".difference")).to_contain_text("db.refunds")
            page.locator(".flow-evidence summary").first.click()
            shot("defect")
            page.get_by_role("link",name=f"按原计划复跑 #{plan}").click()
            fixed=run()
            assert fixed["passed"]==8 and not fixed["failed"] and not fixed["skipped"],str(fixed)[:600]
            page.goto(f"{base}/report/{pid}")
            expect(page.get_by_text("查看故障矩阵",exact=False)).to_be_visible()
            expect(page.get_by_text("最近执行结果",exact=True)).to_be_attached()
            final=report()
            assert final["executions"]["total"]==16 and final["counts"]["defects"]==1
            assert final["flow_study"]["experiment"]["detected"]==5
            assert not final["flaky_cases"] and not errors,errors
            shot("report")
            extra = page.request.post(base+"/api/projects/", data={"key":"PARCEL","name":"配送轨迹复核"}).json()["id"]
            page.goto(f"{base}/flow-lab/{extra}")
            expect(page.get_by_text("从可重复的操作开始")).to_be_visible()
            with page.expect_response(lambda r:r.url.endswith(f"/projects/{extra}/flows") and r.request.method=="POST") as got:
                page.get_by_label("脱敏轨迹文件").set_input_files(HERE/"delivery-traces.json")
            assert got.value.ok, got.value.status
            expect(page.locator(".scenario")).to_have_count(2)
            expect(page.locator(".scenario").first).to_contain_text("证据冲突")
            expect(page.get_by_role("table",name="逐步观察")).to_contain_text("待接单")
            shot("import")
            page.get_by_role("link",name="转到证据复核",exact=False).click()
            expect(page.get_by_text("申请配送后显示已接单",exact=True).first).to_be_visible()
            assert not errors,errors
            summary={"entry":f"/flow-lab/{pid}?study={sid}","plan":plan,"cases":len(published["traces"]),
                     "steps":len(data["model"]["edges"]),"assertions":sum(len(d["rules"]) for d in published["draft"].values()),
                     "oracle":"decisions.json", "adapter_version":latest["version"],
                     "experiment":{b:{"status":r["status"],"failures":r["failures"]} for b,r in experiment["results"].items()},
                     "experiment_counted_as_formal":False,"formal":final["executions"],"defect":bug,
                     "failure":failure,"fixed_run":fixed["run_id"],"corrected_results":[i["result_id"] for i in fixed["details"]],
                     "delivery_import": {"project":extra,"conflicts":got.value.json()["traces"][0]["assessment"]["conflicts"]},
                     "page_errors":errors}
            (output/"acceptance.json").write_text(json.dumps(summary,ensure_ascii=False,indent=2)+"\n")
            print("验收通过",summary["formal"],base+summary["entry"],flush=True)
        except Exception:
            print("page errors",errors,flush=True)
            shot("diagnostic")
            raise
        finally:
            browser.close()


def main():
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--output",type=Path,required=True)
    cli.add_argument("--port",type=int,default=0)
    cli.add_argument("--keep",action="store_true")
    args=cli.parse_args()
    if not (demo.FRONTEND/"index.html").is_file():
        raise SystemExit("请先构建 frontend")
    with tempfile.TemporaryDirectory(prefix="order-demo-") as db,ExitStack() as stack:
        app=demo.make_application(Path(db)/"demo.sqlite3")
        server=stack.enter_context(make_server("127.0.0.1",args.port,app,demo.LocalServer,demo.QuietHandler))
        base=demo.start(stack,server)
        exercise(base,args.output)
        if args.keep:
            try:
                threading.Event().wait()
            except KeyboardInterrupt:
                pass


if __name__=="__main__":
    main()
