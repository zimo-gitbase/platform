"""Real local Django + built UI regression for project-list failure and switching.

The one simulated 500 is a disposable browser-route failure, followed by actual
API requests to the same isolated test database. No user data or remote service.
"""
import importlib.util
import os
import pathlib
import subprocess
import sys
from tempfile import TemporaryDirectory

import requests
from playwright.sync_api import sync_playwright, expect

ROOT = pathlib.Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("workflow", ROOT / "tools/browser-workflow-acceptance.py")
w = importlib.util.module_from_spec(spec)
spec.loader.exec_module(w)


def main():
    assert os.environ.get("PW_CHROMIUM_PATH"), "set PW_CHROMIUM_PATH"
    with TemporaryDirectory(prefix="project-switch-") as td:
        db = pathlib.Path(td) / "test.sqlite"
        w.setup(db)
        backend_port = w.port()
        base = f"http://127.0.0.1:{backend_port}"
        proc = subprocess.Popen(
            [sys.executable, str(ROOT / "tools/browser-workflow-acceptance.py"), "serve", str(db), str(backend_port)],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        try:
            w.ready(base + "/api/health/")
            projects = []
            for key, name in [("SWALPHA", "Switch Alpha"), ("SWBETA", "Switch Beta")]:
                res = requests.post(base + "/api/projects/", json={"key": key, "name": name}, timeout=10)
                res.raise_for_status()
                projects.append(res.json()["id"])
            alpha, beta = projects
            import django
            django.setup()
            from apps.requirements_mgmt.models import Requirement
            from apps.testcases.models import TestCase
            Requirement.objects.create(project_id=alpha, code="REQ-1", title="Alpha independent requirement")
            Requirement.objects.create(project_id=beta, code="REQ-1", title="Beta independent requirement")
            TestCase.objects.create(project_id=alpha, code="TC-1", title="Alpha independent case", kind="ui")
            TestCase.objects.create(project_id=beta, code="TC-1", title="Beta independent case", kind="ui")

            with sync_playwright() as pw, pw.chromium.launch(executable_path=os.environ["PW_CHROMIUM_PATH"]) as br:
                page = br.new_page(viewport={"width":1440,"height":950}, locale="zh-CN")
                page.add_init_script(f"localStorage.setItem('platform_current_project','{beta}')")
                fail = True
                errors = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                def route(r):
                    url = r.request.url
                    if not url.startswith(base) and not url.startswith("data:"):
                        return r.abort()
                    if fail and url.startswith(base + "/api/projects/"):
                        return r.fulfill(status=500, content_type="text/plain", body="")
                    return r.continue_()
                page.route("**/*", route)
                page.goto(base + f"/test-mgmt/{alpha}/requirements")
                expect(page.get_by_test_id("project-load-error")).to_be_visible(timeout=30000)
                expect(page.get_by_test_id("project-switcher")).not_to_contain_text(str(beta))
                expect(page.get_by_test_id("tm-load-error")).to_be_visible(timeout=30000)
                expect(page.get_by_role("tab",name="需求管理 (—)")).to_be_visible()
                assert not page.locator(".tm-split").count()
                print("PASS unavailable API: cached project ID not shown, failure explicit, counts unknown", flush=True)
                fail = False
                page.locator("aside.side").hover()
                page.get_by_test_id("project-retry").click()
                expect(page.get_by_test_id("project-switcher")).to_contain_text("Switch Alpha",timeout=25000)
                expect(page.get_by_text("Alpha independent requirement", exact=True)).to_be_visible(timeout=25000)
                expect(page.get_by_role("tab",name="需求管理 (1)")).to_be_visible()
                expect(page.get_by_test_id("project-load-error")).not_to_be_visible()
                def switch(name):
                    page.locator("aside.side").hover()
                    page.get_by_test_id("project-switcher").click()
                    page.locator(".el-select-dropdown__item").filter(has_text=name).click()
                switch("Switch Beta")
                expect(page).to_have_url(base+f"/test-mgmt/{beta}/requirements",timeout=25000)
                expect(page.get_by_text("Beta independent requirement",exact=True)).to_be_visible(timeout=25000)
                expect(page.get_by_text("Alpha independent requirement",exact=True)).not_to_be_visible()
                page.get_by_role("tab",name="测试用例 (1)").click()
                expect(page).to_have_url(base+f"/test-mgmt/{beta}/testcases",timeout=25000)
                expect(page.get_by_text("Beta independent case",exact=True)).to_be_visible(timeout=25000)
                switch("Switch Alpha")
                expect(page).to_have_url(base+f"/test-mgmt/{alpha}/testcases",timeout=25000)
                expect(page.get_by_text("Alpha independent case",exact=True)).to_be_visible(timeout=25000)
                expect(page.get_by_text("Beta independent case",exact=True)).not_to_be_visible()
                assert not errors, errors
                print("PASS true backend recovery, deep-link reconciliation, two-way project switch, same tab and project data isolation",flush=True)
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=6)
            except subprocess.TimeoutExpired:
                proc.kill()


if __name__ == "__main__":
    main()
