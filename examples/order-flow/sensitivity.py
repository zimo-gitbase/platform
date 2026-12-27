"""Measure a weak and a reviewed check against the same isolated repeated-cancellation fault."""
import argparse
import json
import tempfile
from contextlib import ExitStack
from pathlib import Path
from wsgiref.simple_server import make_server

from demo import demo, HERE


def exercise(base, output):
    from django.contrib.auth import get_user_model
    from apps.flow_lab import probe, services
    from apps.projects.models import Project
    from playwright.sync_api import expect
    expect.set_options(timeout=30000)

    output.mkdir(parents=True, exist_ok=True)
    decision = json.loads((HERE / "decisions.json").read_text())["retry"]
    results = {}
    owner, _ = get_user_model().objects.get_or_create(username="steven", defaults={"is_staff": True})
    p = Project.objects.create(key="CHECK", name="重复退款断言对照", owner=owner)
    key, title, actions = next(t for t in probe.variations(probe.shop.ACTIONS) if t[0] == "retry")
    with probe.chromium() as browser:
        steps = probe.record(browser, "reference", actions)
    trace = {"key": key, "title": title, "steps": steps}
    # Create separate immutable reviews of one captured path outside Playwright's event loop.
    studies = {label: services.create(p, owner, [trace], "orders") for label in ("http_only", "reviewed")}
    with probe.chromium() as browser:
        page = browser.new_page(viewport={"width": 1580, "height": 1100}, locale="zh-CN", reduced_motion="reduce")
        page.set_default_timeout(30000)
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.add_init_script(f"localStorage.setItem('platform_current_project','{p.id}')")
        for label, study in studies.items():
            url = f"{base}/api/projects/{p.pk}/flows/{study.pk}"
            page.goto(f"{base}/flow-lab/{p.pk}?study={study.pk}")
            page.get_by_role("button", name="进入独立会审").click()
            assert page.get_by_placeholder("会审决定编号").input_value() == ""
            page.get_by_placeholder("会审决定编号").fill("HTTP-ONLY" if label == "http_only" else decision["decision_ref"])
            page.get_by_placeholder("写明前置条件与可验证的结果").fill(
                "再次取消返回成功响应。" if label == "http_only" else decision["claim"])
            rules = [{"step": 4, "field": "api.http", "expected": 200}] if label == "http_only" else decision["rules"]
            for rule in rules:
                page.get_by_role("button", name="新增断言").click()
                editor = page.locator(".rule").last
                editor.get_by_label("步骤").select_option(str(rule["step"]))
                editor.get_by_label("断言字段").select_option(rule["field"])
                editor.get_by_label("独立预期").fill(str(rule["expected"]))
            with page.expect_response(url + "/draft") as saved:
                page.get_by_role("button", name="保存草稿").click()
            assert saved.value.ok and saved.value.json()["draft"]["retry"]["rules"] == rules
            page.reload()
            page.get_by_role("button", name="进入独立会审").click()
            expect(page.locator(".rule")).to_have_count(len(rules))
            page.get_by_role("button", name="确认全部并生成计划").click()
            with page.expect_response(url + "/publish") as got:
                page.get_by_role("button", name="确认发布").click()
            assert got.value.ok, got.value.status
            campaign = page.request.post(url + "/campaigns", data={}).json()
            for build in ("reference", "double"):
                response = page.request.post(url + f"/campaigns/{campaign['id']}", timeout=110000,
                                             data={"revision": campaign["revision"], "build": build})
                assert response.ok, response.status
                campaign = response.json()
            control, mutant = (campaign["results"][b] for b in ("reference", "double"))
            assert control["status"] == "passed" and campaign["score"] is None
            assert mutant["status"] == ("missed" if label == "http_only" else "detected")
            results[label] = campaign["results"]
            if label == "http_only":
                page.goto(f"{base}/flow-lab/{p.pk}?study={study.pk}&tab=matrix")
                expect(page.locator(".callout.danger summary")).to_contain_text("重复退款漏检")
                expect(page.locator(".callout.danger")).to_contain_text("退款笔数")
                page.locator(".callout.danger").scroll_into_view_if_needed()
                page.screenshot(path=output / "missed.png", animations="disabled")
        report = page.request.get(f"{base}/api/projects/{p.pk}/report/").json()
        assert report["executions"]["total"] == report["counts"]["defects"] == 0
        case = got.value.json()["traces"][0]["case_id"]
        page.goto(f"{base}/testcase/{case}")
        with page.expect_response(f"{base}/api/testcases/{case}/run", timeout=90000) as run:
            page.get_by_role("button", name="执行（失败自动建 BUG）").click()
        assert run.value.ok and run.value.json()["status"] == "passed"
        expect(page.locator(".flow-evidence")).to_contain_text("ORDER-03")
        assert not errors, errors
        results["single_case"] = run.value.json()
        (output / "sensitivity.json").write_text(json.dumps(results, ensure_ascii=False, indent=2) + "\n")
        print("已复测单条用例，HTTP 断言漏检，独立资金断言检出。")


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--output", required=True, type=Path)
    args = cli.parse_args()
    with tempfile.TemporaryDirectory(prefix="order-check-") as directory, ExitStack() as stack:
        app = demo.make_application(Path(directory) / "demo.sqlite3")
        server = stack.enter_context(make_server("127.0.0.1", 0, app, demo.LocalServer, demo.QuietHandler))
        exercise(demo.start(stack, server), args.output)


if __name__ == "__main__":
    main()
