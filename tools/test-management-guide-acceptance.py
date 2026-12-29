"""Exercise Test Management against the built UI and a disposable Django database.

Run after npm run build in frontend. Set PW_CHROMIUM_PATH to a local Chromium.
Optional GUIDE_SCREENSHOTS writes visual evidence outside the repository.
"""
import importlib.util
import os
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

import requests
from playwright.sync_api import expect, sync_playwright

WORKFLOW = Path(__file__).with_name("browser-workflow-acceptance.py")
spec = importlib.util.spec_from_file_location("workflow", WORKFLOW)
workflow = importlib.util.module_from_spec(spec)
spec.loader.exec_module(workflow)


def screenshot(page, name):
    if directory := os.environ.get("GUIDE_SCREENSHOTS"):
        page.mouse.move(400, 12)
        page.evaluate("document.fonts.ready")
        expect(page.locator(".tm-page .el-loading-mask:visible, .el-message:visible")).to_have_count(0)
        page.screenshot(path=str(Path(directory) / (name + ".png")), animations="disabled")


def open_tool(page, test_id):
    page.get_by_test_id("tm-tools").click()
    page.get_by_test_id(test_id).click()


def check_start(page, entry):
    page.goto(entry)
    start = page.get_by_test_id("tm-start")
    expect(start).to_be_visible(timeout=25000)
    expect(start.locator("li b")).to_have_text(["探索产品", "核对需求", "编写用例", "执行测试"])
    expect(start.locator('[aria-current="step"]')).to_contain_text("探索产品")
    expect(page.locator(".ph-actions button")).to_have_count(3)
    expect(page.locator(".tm-kpis, .tm-mod-main, .rr")).to_have_count(0)
    expect(page.get_by_test_id("tm-browser-workspace")).to_be_in_viewport()
    screenshot(page, "start")
    page.get_by_test_id("tm-tools").click()
    menu = page.locator(".req-tools")
    expect(menu).to_be_visible()
    expect(menu).to_contain_text("完成后直接入库")
    expect(menu).to_contain_text("查看成果")
    screenshot(page, "tools")
    page.keyboard.press("Escape")
    expect(menu).not_to_be_visible()

    page.evaluate("localStorage.setItem('platform_user_zoom','1.5'); localStorage.setItem('platform_theme','light')")
    page.set_viewport_size({"width": 1024, "height": 720})
    page.reload()
    expect(start).to_be_visible()
    expect(page.get_by_test_id("tm-browser-workspace")).to_be_in_viewport()
    assert start.evaluate("e => e.scrollWidth <= e.clientWidth + 1")
    screenshot(page, "start-compact")
    page.get_by_test_id("tm-tools").press("Enter")
    expect(page.get_by_test_id("tm-matrix-btn")).to_be_in_viewport()
    page.keyboard.press("Escape")
    expect(menu).not_to_be_visible()
    page.evaluate("localStorage.setItem('platform_user_zoom','1'); localStorage.setItem('platform_theme','dark')")
    page.set_viewport_size({"width": 1440, "height": 920})
    page.reload()
    expect(start).to_be_visible()
    print("PASS empty project, one recommended action, keyboard and compact light theme", flush=True)



def check_unavailable_inputs(page, base, project):
    start = page.get_by_test_id("tm-start")
    error = page.get_by_test_id("tm-load-error")
    refresh = page.get_by_test_id("tm-refresh")
    # 200 with an incorrect payload must not be treated as an empty project.
    requirements = base + f"/api/projects/{project}/requirements/"
    page.route(requirements, lambda r: r.fulfill(status=200, json={"requirements": None}))
    refresh.click()
    expect(error).to_contain_text("需求返回格式不完整")
    expect(start).not_to_be_visible()
    expect(page.get_by_role("tab", name="需求管理 (—)")).to_be_visible()
    page.unroute(requirements)
    refresh.click()
    expect(start).to_be_visible()

    # An incomplete paginated list can hide blocking cases.
    testcases = "**/api/projects/*/testcases/?*"
    page.route(testcases, lambda r: r.fulfill(status=200, json={
        "testcases": [], "total": 2, "offset": 0, "has_more": True}))
    refresh.click()
    expect(error).to_contain_text("分页无进展")
    expect(start).not_to_be_visible()
    page.unroute(testcases)
    refresh.click()
    expect(start).to_be_visible()

    # A failed status check is not evidence that no generation is running.
    reverse = base + f"/api/projects/{project}/requirements/reverse-jobs"
    page.route(reverse, lambda r: r.fulfill(status=503, json={"error":"生成状态暂不可用"}))
    refresh.click()
    expect(page.get_by_test_id("tm-guide-unavailable")).to_contain_text("状态未确认")
    expect(start).not_to_be_visible()
    page.get_by_test_id("tm-tools").click()
    expect(page.get_by_test_id("tm-reverse-btn")).to_have_class(re.compile("is-disabled"))
    expect(page.get_by_test_id("tm-browser-workspace")).to_be_visible()
    page.keyboard.press("Escape")
    page.unroute(reverse)
    refresh.click()
    expect(start).to_be_visible()
    print("PASS malformed data, incomplete pagination and unknown job state do not imply a fresh project; recovery verified", flush=True)


def check_tools(page, entry, project):
    # Opening each route is deliberate. No scans, imports or model requests are started.
    for test_id, title in (
        ("tm-reverse-btn", "从源码生成需求"),
        ("tm-dual-mining-btn", "双源深度需求挖掘 & PRD 逆向工作台"),
        ("tm-blackbox-discover-btn", "黑盒逆向发掘需求"),
    ):
        open_tool(page, test_id)
        dialog = page.get_by_role("dialog", name=title)
        expect(dialog).to_be_visible()
        assert dialog.evaluate("el => el.closest('.el-overlay').parentElement === document.body"), title
        if test_id == "tm-reverse-btn":
            expect(dialog).to_contain_text("直接写入当前项目")
            expect(dialog.get_by_role("button", name="开始生成")).to_be_disabled()
        dialog.locator(".el-dialog__headerbtn").click()
        expect(dialog).not_to_be_visible()
    open_tool(page, "tm-preview-prd-btn")
    expect(page.locator(".el-message")).to_contain_text("暂无可预览的文档")
    expect(page.get_by_role("dialog")).not_to_be_visible()
    open_tool(page, "tm-matrix-btn")
    expect(page).to_have_url(entry.split("/test-mgmt/")[0] + f"/matrix/{project}")
    expect(page.locator(".hero .ring")).to_be_visible()
    page.goto(entry)
    expect(page.get_by_test_id("tm-start")).to_be_visible()
    print("PASS three alternative tools, empty PRD preview and traceability matrix", flush=True)


def check_job_and_manual_entry(page, project):
    from apps.requirements_mgmt.models import RequirementReverseJob
    # A running status fixture exercises real GET + cancel without invoking an AI provider.
    with ThreadPoolExecutor(max_workers=1) as pool:
        pool.submit(RequirementReverseJob.objects.create, project_id=project, stage="等待处理").result()
    page.reload()
    status = page.get_by_test_id("tm-reverse-status")
    expect(status).to_contain_text("等待处理")
    expect(page.get_by_test_id("tm-start")).not_to_be_visible()
    page.get_by_test_id("tm-tools").click()
    expect(page.get_by_test_id("tm-reverse-btn")).to_have_class(re.compile("is-disabled"))
    page.keyboard.press("Escape")
    status.get_by_role("button", name="取消").click()
    expect(status).to_contain_text("已取消")
    expect(page.get_by_test_id("tm-start")).to_be_visible()

    page.get_by_test_id("tm-add-module-btn").click()
    page.get_by_role("dialog", name="新建功能模块").locator("input").first.fill("项目设置")
    page.get_by_test_id("tm-confirm-add-module").click()
    expect(page.get_by_test_id("tm-module-sidebar")).to_contain_text("项目设置")
    page.get_by_test_id("tm-create-btn").click()
    form = page.get_by_role("dialog", name="新建需求")
    expect(form).to_contain_text("项目设置")
    form.locator("input").first.fill("保存项目名称")
    form.get_by_role("button", name="创建").click()
    expect(page.locator(".tm-mod-main")).to_contain_text("保存项目名称")
    expect(page.get_by_test_id("tm-start")).not_to_be_visible()
    expect(page.locator(".tm-kpis")).to_be_visible()
    page.get_by_test_id("tm-tools").click()
    expect(page.get_by_test_id("tm-browser-workspace")).to_be_visible()
    page.keyboard.press("Escape")
    print("PASS running job guard, cancellation, module creation and first manual requirement", flush=True)


def check_next_steps(page, base, project, entry):
    from apps.requirements_mgmt.models import Requirement, RequirementClarification, RequirementReviewIssue
    from apps.traceability.models import RequirementCaseLink

    banner = page.get_by_test_id("tm-next")
    go = page.get_by_test_id("tm-next-action")

    def at(action):
        expect(banner).to_have_attribute("data-action", action, timeout=20000)
        expect(page.get_by_test_id("tm-start")).not_to_be_visible()

    at("create")
    # Add an independent requirement in another module. A pending question must
    # take precedence even while search and the selected module hide that row.
    requests.post(base + f"/api/projects/{project}/product-modules", json={
        "action": "create_path", "path": "服务监控", "kind": "manual",
    }, timeout=10).raise_for_status()
    res = requests.post(base + f"/api/projects/{project}/requirements/", json={
        "title": "读取服务状态", "module": "服务监控",
        "content": "用户可查询当前服务是否可用。", "acceptance_criteria": "服务正常时，状态接口应返回 200。",
    }, timeout=10)
    res.raise_for_status()
    other = res.json()["id"]
    with ThreadPoolExecutor(max_workers=1) as pool:
        def db(fn, *args, **kwargs):
            return pool.submit(fn, *args, **kwargs).result()

        db(RequirementReviewIssue.objects.create, requirement_id=other, category="scenario_gap",
           description="请确认服务可用时的响应状态。")
        db(RequirementClarification.objects.create, requirement_id=other, question="需要登录吗？")
        page.get_by_test_id("tm-refresh").click()
        at("review")
        expect(banner).to_contain_text("读取服务状态")
        page.locator(".tm-scope-bar input").fill("没有匹配的文字")
        expect(page.locator(".tm-mod-main .tempty")).to_be_visible()
        at("review")
        page.locator(".tm-scope-bar input").clear()
        page.get_by_test_id("mod-node-all").click()
        expect(page.locator(".tm-mod-main")).to_contain_text("读取服务状态")
        screenshot(page, "review")
        go.click()
        expect(page).to_have_url(base + f"/requirement/{other}#review")
        review = page.get_by_test_id("tm-review")
        expect(review).to_contain_text("状态接口应返回 200")
        review.get_by_role("button", name="已解决").click()
        expect(review.get_by_role("button", name="重新打开")).to_be_visible()
        review.get_by_role("button", name="返回需求管理").click()
        at("review")
        go.click()
        review.get_by_placeholder("补充业务背景答案…").fill("无需登录")
        review.get_by_role("button", name="提交").click()
        expect(review).to_contain_text("答：无需登录")
        review.get_by_role("button", name="返回需求管理").click()
        at("create")
        print("PASS cross-module review, filter isolation, stored acceptance criteria and clarification priority", flush=True)

        expect(banner).to_contain_text("2 条")
        banner.get_by_role("combobox").click()
        page.get_by_role("option", name=re.compile("读取服务状态")).click()
        go.click()
        dialog = page.get_by_role("dialog", name="新建测试用例")
        expect(dialog).to_contain_text("读取服务状态")
        expect(dialog).to_contain_text("服务监控")
        dialog.locator("input").first.fill("查询服务健康状态返回成功")
        dialog.get_by_role("button", name="创建").click()
        expect(dialog).not_to_be_visible()
        expect(banner).to_contain_text("1 条")
        link = db(RequirementCaseLink.objects.select_related("testcase").get, requirement_id=other)
        assert link.testcase.module == "服务监控"
        assert link.testcase.module_node_id == db(Requirement.objects.get, pk=other).module_node_id
        assert link.testcase.module_node_id
        db(Requirement.objects.filter(project_id=project).exclude(id=other).update, status="archived")
        page.get_by_test_id("tm-refresh").click()
        at("script")
        screenshot(page, "script")
        go.click()
        expect(page).to_have_url(base + f"/testcase/{link.testcase_id}")
        page.get_by_placeholder("/api/health/", exact=True).fill("/api/health/")
        page.get_by_role("button", name="一键生成代码", exact=True).click()
        expect(page.locator(".artifacts .artifact").first).to_be_visible(timeout=15000)
        page.goto(entry)
        at("plan")
        go.click()
        expect(page).to_have_url(base + f"/plans/{project}")
        page.locator(".caseitem .ctitle").first.click()
        page.locator(".create-row input").fill("隔离环境健康检查")
        page.get_by_role("button", name="创建计划", exact=True).click()
        run = page.get_by_role("button", name="批量执行", exact=True)
        expect(run).to_be_enabled()
        page.get_by_placeholder("http://127.0.0.1:9000", exact=True).first.fill(base)
        with page.expect_response(re.compile(r"/api/plans/\d+/run$"), timeout=45000) as result:
            run.click()
        summary = result.value.json()
        assert (summary["total"], summary["passed"], summary["failed"], summary["skipped"]) == (1, 1, 0, 0)
        expect(page.locator(".sbox.ok b")).to_have_text("1")
        print("PASS selected requirement, inherited module, generated API script and real local test plan (1 passed, 0 skipped)", flush=True)

        page.goto(entry)
        at("report")
        go.click()
        expect(page).to_have_url(base + f"/report/{project}")
        expect(page.locator(".verdict")).to_be_visible()
        # A genuine historical pass remains in the database but must not
        # drive the current-version UI recommendation after script changes.
        from apps.codegen.models import TestCodeArtifact, CodeVersion
        artifact = db(TestCodeArtifact.objects.get, testcase_id=link.testcase_id)
        db(TestCodeArtifact.objects.filter(pk=artifact.pk).update, status="stale")
        page.goto(entry)
        at("script")
        expect(banner).to_contain_text("待复核")
        old_code = db(CodeVersion.objects.get, artifact_id=artifact.pk, version_no=artifact.current_version)
        bumped = artifact.current_version + 1
        db(CodeVersion.objects.create, artifact_id=artifact.pk, version_no=bumped,
           content=old_code.content, based_on_testcase_version=old_code.based_on_testcase_version, source="manual_edit")
        db(TestCodeArtifact.objects.filter(pk=artifact.pk).update, status="fresh", current_version=bumped)
        page.get_by_test_id("tm-refresh").click()
        at("plan")
        expect(banner).to_contain_text("尚无完整的当前版本通过记录")
        print("PASS historical successful execution cannot mark a changed script ready or tested", flush=True)
        db(Requirement.objects.filter(pk=other).update, current_version=2)
        page.goto(entry)
        at("links")
        expect(banner).to_contain_text("旧版本")
        db(Requirement.objects.filter(pk=other).update, status="archived")
        page.get_by_test_id("tm-refresh").click()
        at("archive")
        go.click()
        expect(page.locator(".tm-mod-main")).to_contain_text("读取服务状态")
        expect(page.locator(".tm-mod-main")).to_contain_text("保存项目名称")
        print("PASS historical link and archived-only project never treated as a fresh project", flush=True)



def main():
    assert (workflow.DIST / "index.html").is_file(), "build frontend first"
    with TemporaryDirectory(prefix="tm-guide-") as tmp:
        db = Path(tmp) / "test.sqlite"
        workflow.setup(db)
        port = workflow.port()
        base = f"http://127.0.0.1:{port}"
        proc = subprocess.Popen([sys.executable, str(WORKFLOW), "serve", str(db), str(port)])
        try:
            workflow.ready(base + "/api/health/")
            import django
            django.setup()
            result = requests.post(base + "/api/projects/", json={"key": "GUIDE", "name": "测试管理体验"}, timeout=10)
            result.raise_for_status()
            project = result.json()["id"]
            entry = base + f"/test-mgmt/{project}/requirements"
            with sync_playwright() as pw, pw.chromium.launch(executable_path=os.environ["PW_CHROMIUM_PATH"]) as browser:
                expect.set_options(timeout=15000)
                page = browser.new_page(locale="zh-CN", viewport={"width": 1440, "height": 920})
                page.add_init_script(f"localStorage.setItem('platform_current_project','{project}')")
                page.route("**/*", lambda r: r.continue_() if r.request.url.startswith((base + "/", "data:")) else r.abort())
                errors = []
                page.on("pageerror", lambda error: errors.append(str(error)))
                check_start(page, entry)
                check_unavailable_inputs(page, base, project)
                check_tools(page, entry, project)
                check_job_and_manual_entry(page, project)
                check_next_steps(page, base, project, entry)
                assert not errors, errors
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=6)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()


if __name__ == "__main__":
    main()
