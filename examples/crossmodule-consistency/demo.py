"""Run a local browser acceptance against fresh, disposable platform and ticket databases."""
import argparse
import importlib.util
import json
import os
import shutil
import tempfile
import threading
from contextlib import ExitStack
from copy import deepcopy
from pathlib import Path
from wsgiref.simple_server import make_server

from verify import assess, read

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("local_demo", HERE.parent / "seat-review/demo.py")
local = importlib.util.module_from_spec(spec)
spec.loader.exec_module(local)


def write(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def capture(page, path):
    page.evaluate("async () => { await document.fonts.ready; await new Promise(requestAnimationFrame) }")
    page.screenshot(path=path, type="jpeg", quality=78, animations="disabled")


def frozen_versions(plan_id):
    """Fetch the read-only version rows *used by the plan*, not the latest rows."""
    from apps.codegen.models import CodeVersion
    from apps.executions.models import TestPlan
    from apps.testcases.models import TestCaseVersion

    plan = TestPlan.objects.get(pk=plan_id)
    case, = plan.snapshot["cases"]
    version = TestCaseVersion.objects.values("testcase_id", "version_no", "test_data").get(
        testcase_id=case["testcase_id"], version_no=case["testcase_version"])
    code = CodeVersion.objects.values("artifact_id", "version_no", "based_on_testcase_version", "content").get(
        artifact_id=case["artifact_id"], version_no=case["code_version"])
    return {"plan_id": plan_id, "snapshot": plan.snapshot, "testcase_version": version, "code_version": code}


def incomplete_inputs(trace):
    # Derived negative controls, not evidence that the fixture itself suffered a storage outage.
    fields = ("role", "action", "ui", "reload", "api", "requests", "before", "db", "checkpoint")
    source = trace["steps"][-1]
    traces = []
    for key, title in (("no-ledger", "缺少读库权限"), ("cut-window", "采集窗口提前结束")):
        step = {k: deepcopy(source[k]) for k in fields}
        if key == "no-ledger":
            del step["before"], step["db"]
            step["storage"] = "unobserved"
        step["checkpoint"] = {"complete": False, "reason": title}
        traces.append({"key": key, "title": title, "steps": [step]})
    return {"traces": traces}


def run_browser(base, output):
    from playwright.sync_api import expect, sync_playwright

    policy = read(HERE / "decision.json")
    errors = []
    expect.set_options(timeout=20000)
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=os.environ.get("CHROMIUM_PATH") or shutil.which("chromium"))
        page = browser.new_page(viewport={"width": 1520, "height": 1050}, locale="zh-CN", reduced_motion="reduce",
                                accept_downloads=False, service_workers="block")
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.set_default_timeout(30000)
        def button(name):
            return page.get_by_role("button", name=name, exact=True)
        def require_response(response):
            if not response.ok:
                raise RuntimeError(f"{response.status} {response.url}: {response.text()[:800]}")
            return response.json()
        def execute(plan):
            with page.expect_response(lambda r: r.url == base + f"/api/plans/{plan}/run" and r.request.method == "POST",
                                      timeout=180000) as response:
                button("批量执行").click()
            return require_response(response.value)
        def checkpoint_table():
            return page.get_by_role("table", name="票务检查点")
        try:
            project = require_response(page.request.post(base + "/api/projects/",
                       data={"key": "TICKETS", "name": "票务退款一致性验收"}))
            pid = project["id"]
            root = base + f"/api/projects/{pid}"
            page.add_init_script(f"localStorage.setItem('platform_current_project','{pid}')")
            page.goto(base + f"/test-mgmt/{pid}/requirements")
            button("流程验证").click()
            button("自主探索").click()
            page.get_by_label("隔离应用").select_option("walk-tickets")
            page.get_by_label("路径上限").fill("4")
            with page.expect_response(lambda r: r.url == root + "/flows" and r.request.method == "POST",
                                      timeout=180000) as created:
                button("开始探索").click()
            study = require_response(created.value)
            assert study["adapter"] == "walk-tickets" and len(study["traces"]) == 4
            trace = next(t for t in study["traces"] if t["key"] == "ticket-redelivery")
            for action in ("取消并观察回执丢失", "重投退款事件"):
                page.get_by_role("tab", name="反例检索").click()
                page.get_by_label("比较角色").select_option("票务运营")
                page.get_by_label("末步操作").select_option(action)
                page.get_by_label("响应范围").select_option("success")
                page.get_by_label("字段 A").select_option("reload.receipt_cents")
                page.get_by_label("字段 B").select_option("db.refund_cents")
                with page.expect_response(root + f"/flows/{study['id']}/challenge") as compared:
                    button("查找反例").click()
                study = require_response(compared.value)
            page.get_by_role("tab", name="流程与风险").click()
            page.locator(".scenario").filter(has_text=trace["title"]).click()
            expect(checkpoint_table()).to_be_visible()
            region = page.get_by_role("region", name="跨模块检查点")
            expect(region).to_contain_text("服务端重叠时间")
            expect(region).to_contain_text("退款流水")
            checkpoint_table().get_by_role("button", name="并发购票").click()
            expect(region.get_by_text("buy-A", exact=True)).to_be_visible()
            expect(region.get_by_text("buy-B", exact=True)).to_be_visible()
            region.scroll_into_view_if_needed()
            capture(page, output / "concurrency.jpg")
            checkpoint_table().get_by_role("button", name="重投退款事件").click()
            expect(region.get_by_text("流水 2", exact=True)).to_be_visible()
            region.scroll_into_view_if_needed()
            capture(page, output / "checkpoints.jpg")
            # Save the same JSON returned on the explorer network request; never trigger a browser download.
            write(output / "study.json", study)
            print("Captured four paths and visible checkpoint evidence.", flush=True)

            page.get_by_role("link", name="复核本条路径").click()
            page.get_by_role("tab", name="评审与验收").click()
            expect(page.locator(".path-assertion")).to_have_count(0)
            for label, value in policy.items():
                if label == "rules":
                    continue
                field = page.get_by_role("textbox", name=label, exact=True)
                expect(field).to_have_value("")
                field.fill(value)
            for step, field, value in policy["rules"]:
                button("新增路径断言").click()
                editor = page.locator(".path-assertion").last
                editor.get_by_label("步骤和字段").select_option(f"{step}|{field}")
                editor.get_by_label("路径预期").fill(str(value))
            review_url = root + f"/behavior-reviews/{trace['point']}"
            with page.expect_response(review_url) as saved:
                button("保存草稿").click()
            require_response(saved.value)
            page.reload()
            page.get_by_role("tab", name="评审与验收").click()
            expect(page.locator(".path-assertion")).to_have_count(len(policy["rules"]))
            with page.expect_response(review_url + "/publish") as published:
                button("确认并生成用例与计划").click()
            decision = require_response(published.value)
            plan = decision["plan_id"]
            page.get_by_role("link", name=f"运行冻结计划 #{plan}").click()
            expect(page.get_by_role("combobox", name="路径重放版本")).to_be_attached()
            observed = execute(plan)
            assert observed["failed"] == 1, str(observed)[:800]
            failed, = observed["details"]
            bug = failed["defect"]["id"]
            print(f"Observed frozen plan failed; tracked defect #{bug}.", flush=True)
            page.goto(base + f"/defect/{bug}")
            failure = page.locator(".failure-evidence > details").filter(has_text=f"结果 #{failed['result_id']}")
            expect(failure).to_have_attribute("open", "")
            expect(failure.locator(".difference").first).to_contain_text("db.refund_cents")
            expect(checkpoint_table()).to_be_visible()
            checkpoint_table().get_by_role("button", name="重投退款事件").click()
            checkpoint_table().scroll_into_view_if_needed()
            capture(page, output / "defect.jpg")
            page.get_by_role("link", name=f"按原计划复跑 #{plan}").click()
            selector = page.get_by_role("combobox", name="路径重放版本")
            page.locator(".el-select").filter(has=selector).click()
            page.get_by_role("option", name="修正版").click()
            corrected = execute(plan)
            assert corrected["passed"] == 1, str(corrected)[:800]
            page.goto(base + f"/report/{pid}")
            expect(page.get_by_text("最近执行结果", exact=True)).to_be_attached()
            report = require_response(page.request.get(root + "/report/"))
            assert not report["flaky_cases"] and not errors
            capture(page, output / "report.jpg")
            page.goto(base + f"/flow-lab/{pid}?study={study['id']}")
            expect(page.locator(".scenario")).to_have_count(4)
            expect(page.locator(".lab")).to_have_attribute("aria-busy", "false")
            expect(page.get_by_role("button", name="导入脱敏轨迹")).to_be_enabled()
            incomplete = incomplete_inputs(trace)
            # This is an explicit local file upload into the disposable project, not a browser download.
            write(output / "partial-input.json", incomplete)
            with page.expect_response(lambda r: r.url == root + "/flows" and r.request.method == "POST") as imported:
                page.get_by_label("脱敏轨迹文件").set_input_files(output / "partial-input.json")
            partial = require_response(imported.value)
            assert partial["adapter"] == "import"
            page.get_by_role("tab", name="流程与风险").click()
            expect(region).to_contain_text("证据不足")
            compact = [{"key": t["key"], "consistency": t["steps"][0]["consistency"],
                        "case_id": t["case_id"], "plan_id": t["plan_id"]} for t in partial["traces"]]
            after = require_response(page.request.get(root + "/report/"))
            assert after["executions"] == report["executions"] and after["counts"]["defects"] == report["counts"]["defects"]
            return study, {"format": "ticket-acceptance/v1", "entry": f"/flow-lab/{pid}?study={study['id']}",
                           "decision": decision, "failure_run": observed, "corrected_run": corrected,
                           "formal": report["executions"], "defects": report["counts"]["defects"],
                           "incomplete": compact, "after_import": {"executions": after["executions"], "defects": after["counts"]["defects"]},
                           "page_errors": errors}
        except Exception:
            # This diagnostic is not a completed acceptance screenshot.
            print("Stopped at", page.url, "browser errors:", errors, flush=True)
            capture(page, output / "diagnostic.jpg")
            raise
        finally:
            browser.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True, help="empty output directory")
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--keep", action="store_true", help="keep disposable project serving for manual inspection")
    args = parser.parse_args()
    if not (local.FRONTEND / "index.html").is_file():
        parser.exit(1, "请先构建 frontend（npm ci && npm run build）。\n")
    output = args.output.resolve()
    output.mkdir(exist_ok=True, parents=True)
    if any(output.iterdir()):
        parser.exit(1, "请使用空目录，避免将旧文件误当成本轮证据。\n")
    with tempfile.TemporaryDirectory(prefix="ticket-platform-") as temp, ExitStack() as stack:
        app = local.make_application(Path(temp) / "study.sqlite3")
        server = stack.enter_context(make_server("127.0.0.1", args.port, app, local.LocalServer, local.QuietHandler))
        base = local.start(stack, server)
        study, archive = run_browser(base, output)
        archive["frozen"] = frozen_versions(archive["decision"]["plan_id"])
        result = assess(study, archive, read(HERE / "decision.json"))
        write(output / "acceptance.json", archive)
        print("Independent recheck:", json.dumps(result, ensure_ascii=False), flush=True)
        if args.keep:
            print("仅本机可见：", base + archive["entry"], flush=True)
            try:
                threading.Event().wait()
            except KeyboardInterrupt:
                pass


if __name__ == "__main__":
    main()
