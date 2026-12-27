"""Run the review workflow through the platform UI against local SUTs, then verify persisted results."""
import argparse
import json
import os
import shutil
import threading
import uuid
from contextlib import ExitStack
from pathlib import Path
from urllib.parse import urlparse

from playwright.sync_api import expect, sync_playwright

from capture import capture
from fixture import fixture


def exercise(base, output):
    url = urlparse(base)
    if url.scheme != "http" or url.hostname not in {"127.0.0.1", "localhost", "::1"} or url.username or url.password:
        raise ValueError("验收只接受本机无凭据 HTTP 平台地址")
    bundle = capture(output)
    with ExitStack() as stack:
        targets = []
        for fixed in (False, True):
            srv = stack.enter_context(fixture(fixed=fixed))
            thread = threading.Thread(target=srv.serve_forever, daemon=True)
            thread.start()
            stack.callback(srv.shutdown)
            targets.append(f"http://127.0.0.1:{srv.server_port}")
        pw = stack.enter_context(sync_playwright())
        browser = pw.chromium.launch(executable_path=os.getenv("CHROMIUM_PATH") or shutil.which("chromium"))
        stack.callback(browser.close)
        context = browser.new_context(viewport={"width":1500,"height":1050}, locale="zh-CN")
        page = context.new_page()
        page.set_default_timeout(25000)
        page_errors = []
        page.on("pageerror", lambda error: page_errors.append(str(error)))
        key = "SEAT-" + uuid.uuid4().hex[:10]
        response = page.request.post(base + "/api/projects/", data={"key":key,"name":"场次预订样例"})
        assert response.status == 201, response.status
        pid = response.json()["id"]
        review_url = f"{base}/api/projects/{pid}/behavior-reviews"
        page.add_init_script(f"localStorage.setItem('platform_current_project','{pid}')")

        def screenshot(name):
            page.evaluate("""async () => {
                await document.fonts.ready
                await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))
                await Promise.all(document.getAnimations().filter(a =>
                   Number.isFinite(a.effect.getTiming().iterations)).map(a => a.finished.catch(() => {})))
            }""")
            page.screenshot(path=output / name, animations="disabled")

        try:
            page.goto(f"{base}/test-mgmt/{pid}/requirements")
            page.get_by_role("button", name="行为证据复核").click()
            expect(page.get_by_role("heading", name="行为证据复核")).to_be_visible()
            with page.expect_response(lambda r: r.url == review_url and r.request.method == "POST") as imported:
                page.get_by_label("观察记录文件").set_input_files(bundle)
            ids = imported.value.json()["ids"]
            assert len(ids) == 6
            expect(page.get_by_text("availability 的记录互相矛盾")).to_be_visible()
            screenshot("review-conflict.png")
            classifications = {p["key"]:p["classification"] for p in page.request.get(review_url).json()["points"]}
            assert classifications == {"seat-full-r1":"conflict","seat-available-r1":"inferred",
                                       "seat-missing-r1":"observed","seat-concurrent-r1":"inferred",
                                       "seat-guest-r1":"observed","seat-cancel-r1":"hypothesis"}
            page.get_by_role("button", name="建议澄清问题").click()
            expect(page.get_by_text("离线规则", exact=True)).to_be_visible()
            page.get_by_role("tab", name="评审与验收").click()
            expect(page.get_by_label("预期字段值（JSON）", exact=True)).to_have_value("")
            fields = {"候选需求点":"余位为零时，列表必须显示场次已满。","业务风险":"下游会向用户展示无法兑现的可订席位。",
                      "反例":"余位为零，接口却返回 open。","验证方案":"选上午场并确认零余位，读取列表的可订状态。",
                      "独立判定依据":"SEAT-DEC-01","仍待确认的问题":"取消后何时重新开放？",
                      "GET 相对路径":"/api/sessions/full","预期 HTTP 状态":"200","响应 JSON 顶层字段":"availability",
                      "预期字段值（JSON）":'"full"'}
            for label,value in fields.items():
                page.get_by_label(label,exact=True).fill(value)
            def submit():
                with page.expect_response(lambda r: r.url.endswith("/publish")) as publish_response:
                    page.get_by_role("button", name="确认并生成用例与计划").click()
                return publish_response.value
            assert submit().status == 400
            expect(page.locator(".workbench [role=alert]").filter(has_text="证据存在冲突")).to_be_visible()
            page.get_by_label("冲突处理依据",exact=True).fill("会审记录确认零余位应为 full，API 的 open 与页面和业务决定冲突。")
            response = submit()
            assert response.ok
            approved = response.json()
            plan_id = approved["plan_id"]
            def run(target, expected):
                page.get_by_placeholder("http://127.0.0.1:9000").first.fill(target)
                with page.expect_response(lambda r: r.url.endswith(f"/plans/{plan_id}/run"), timeout=90000) as got:
                    page.get_by_role("button", name="批量执行", exact=True).click()
                assert got.value.ok, got.value.status
                summary = got.value.json()
                assert summary["total"] == 1 and summary[expected] == 1, summary
                expect(page.get_by_text("本次执行结果", exact=True)).to_be_visible()
                return summary["details"][0]
            page.get_by_role("link",name=f"运行冻结计划 #{plan_id}").click()
            first = run(targets[0], "failed")
            defect = first["defect"]
            page.goto(f"{base}/defect/{defect['id']}")
            page.locator("summary").filter(has_text=f"结果 #{first['result_id']}").click()
            expect(page.locator(".failure-evidence pre")).to_contain_text("open")
            expect(page.locator(".failure-evidence pre")).to_contain_text("full")
            page.locator(".failure-evidence pre").evaluate("el => el.scrollTop = el.scrollHeight")
            screenshot("defect-evidence.png")
            page.get_by_role("link",name=f"按原计划复跑 #{plan_id}").click()
            replay = run(targets[0], "failed")
            assert replay["defect"]["id"] == defect["id"] and not replay["defect"]["created"]
            corrected = run(targets[1], "passed")
            page.goto(f"{base}/behavior-review/{pid}?point={ids[1]}")
            expect(page.get_by_text("多种来源印证了", exact=False)).to_be_visible()
            page.get_by_role("tab", name="评审与验收").click()
            page.get_by_text("页面交互断言", exact=True).click()
            ui_fields = {"候选需求点":"选中仍有余位的下午场，应显示可预订。","业务风险":"用户可能错过有余位的场次。",
                         "反例":"选中下午场后仍显示上午场已满。","验证方案":"选择下午场，核对状态文字。",
                         "独立判定依据":"SEAT-DEC-04","页面相对路径":"/","预期页面 HTTP 状态":"200",
                         "点击控件（可选）":'[data-slot="available"]',"状态控件":"#state","预期可见文本":"可预订"}
            for label, value in ui_fields.items():
                page.get_by_label(label, exact=True).fill(value)
            response = submit()
            assert response.ok, response.status
            ui_approved = response.json()
            api_plan = plan_id
            plan_id = ui_approved["plan_id"]
            page.get_by_role("link", name=f"运行冻结计划 #{plan_id}").click()
            ui_result = run(targets[0], "passed")
            page.goto(f"{base}/report/{pid}")
            expect(page.get_by_text("最近执行结果", exact=True)).to_be_attached()
            report = page.request.get(f"{base}/api/projects/{pid}/report/").json()
            assert not report["flaky_cases"]
            assert report["reviews"] == {"total":6, "pending":4, "superseded":0}
            expect(page.get_by_text("4 个待复核", exact=False)).to_be_visible()
            assert [r["defect"]["id"] for r in report["recent_results"] if r["defect"]] == [defect["id"]] * 2
            assert (report["executions"]["passed"],report["executions"]["failed"],report["executions"]["skipped"]) == (2,2,0)
            bug = page.request.get(f"{base}/api/defects/{defect['id']}/").json()
            assert "超时" not in str(bug["fix_suggestion"]["possible_causes"])
            failures = bug["failures"]
            assert {r["result_id"] for r in failures} == {first["result_id"], replay["result_id"]}
            screenshot("report.png")
            page.goto(f"{base}/testcase/{approved['testcase_id']}")
            expect(page.get_by_role("link", name="查看验收依据 · SEAT-DEC-01")).to_be_visible()
            expect(page.get_by_placeholder("/api/health/")).to_have_count(0)
            page.get_by_role("link", name="查看验收依据 · SEAT-DEC-01").click()
            expect(page.get_by_text("availability 的记录互相矛盾")).to_be_visible()
            page.get_by_role("tab", name="评审与验收").click()
            expect(page.get_by_label("独立判定依据", exact=True)).to_have_value("SEAT-DEC-01")
            expect(page.get_by_label("预期字段值（JSON）", exact=True)).to_be_disabled()
            assert not page_errors, page_errors
            result = {"project":pid,"project_key":key,"entry":f"/test-mgmt/{pid}/requirements",
                      "review":f"/behavior-review/{pid}?point={ids[0]}","classifications":classifications,
                      "decision":"SEAT-DEC-01","missing_resolution_http":400,"model_source":"offline_rule",
                      "ui":{"plan":plan_id,"decision":"SEAT-DEC-04","result":ui_result["result_id"],
                            "testcase":ui_approved["testcase_id"],"requirement":ui_approved["requirement_id"]},
                      "plan":api_plan,"requirement":approved["requirement_id"],"testcase":approved["testcase_id"],
                      "defect":defect,"failed_result":first["result_id"],"replayed_result":replay["result_id"],
                      "corrected_result":corrected["result_id"],"reviews":report["reviews"],"report":report["executions"],"browser_errors":page_errors}
            (output / "acceptance.json").write_text(json.dumps(result,ensure_ascii=False,indent=2)+"\n")
            return result
        except Exception:
            screenshot("diagnostic.png")
            raise


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--platform",default="http://127.0.0.1:5174")
    cli.add_argument("--output",type=Path,required=True)
    args = cli.parse_args()
    print(json.dumps(exercise(args.platform.rstrip("/"),args.output),ensure_ascii=False))
