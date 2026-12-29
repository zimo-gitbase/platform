"""Exercise Test Management against the built UI and a disposable Django database.

Run after npm run build in frontend. Set PW_CHROMIUM_PATH to a local Chromium.
Optional GUIDE_SCREENSHOTS writes visual evidence outside the repository.
"""
import importlib.util
import os
import re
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
    from concurrent.futures import ThreadPoolExecutor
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
                page = browser.new_page(locale="zh-CN", viewport={"width": 1440, "height": 920})
                page.add_init_script(f"localStorage.setItem('platform_current_project','{project}')")
                page.route("**/*", lambda r: r.continue_() if r.request.url.startswith((base + "/", "data:")) else r.abort())
                errors = []
                page.on("pageerror", lambda error: errors.append(str(error)))
                check_start(page, entry)
                check_tools(page, entry, project)
                check_job_and_manual_entry(page, project)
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
