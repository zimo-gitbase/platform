"""Real Django + Chromium test: preview, cancel, confirm, project isolation.

Uses only a brand new disposable SQLite database, never real project data.
"""
import importlib.util
import os
import pathlib
import subprocess
import sys
from tempfile import TemporaryDirectory
from concurrent.futures import ThreadPoolExecutor

import requests
from playwright.sync_api import sync_playwright, expect

ROOT = pathlib.Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("workflow", ROOT / "tools/browser-workflow-acceptance.py")
w = importlib.util.module_from_spec(spec)
spec.loader.exec_module(w)


def main():
    assert os.environ.get("PW_CHROMIUM_PATH"), "set PW_CHROMIUM_PATH"
    with TemporaryDirectory(prefix="project-delete-") as td:
        db = pathlib.Path(td) / "disposable.sqlite"
        w.setup(db)
        pp = w.port()
        base = f"http://127.0.0.1:{pp}"
        # Intentionally no Runner: UI must show that runtime status is unknown.
        os.environ["EXECUTOR_TS_URL"] = f"http://127.0.0.1:{w.port()}"
        proc = subprocess.Popen([sys.executable, str(ROOT / "tools/browser-workflow-acceptance.py"),
                                  "serve", str(db), str(pp)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            w.ready(base + "/api/health/")
            ids = []
            for key, name in [("DELETEUI", "Disposable project"), ("KEEPUI", "Separate project")]:
                res = requests.post(base + "/api/projects/",json={"name":name,"key":key},timeout=10)
                res.raise_for_status()
                ids.append(res.json()["id"])
            target, keep = ids
            import django
            django.setup()
            from django.contrib.auth import get_user_model
            from apps.projects.models import ProductModule, Project
            # Historical project was created by a different owner. The actual
            # local operator is an existing platform superuser, not elevated
            # by the deletion endpoint.
            old_owner=get_user_model().objects.create(username="historical-owner")
            operator=get_user_model().objects.get(username="steven")
            operator.is_superuser=True
            operator.save(update_fields=["is_superuser"])
            Project.objects.filter(pk=target).update(owner=old_owner)
            from apps.requirements_mgmt.models import Requirement
            from apps.testcases.models import TestCase
            from apps.defects.models import Defect
            parent=ProductModule.objects.create(project_id=target,name="Parent",path="Parent",stable_key="parent")
            child=ProductModule.objects.create(project_id=target,parent=parent,name="Child",path="Parent/Child",stable_key="child")
            Requirement.objects.create(project_id=target,code="REQ-1",title="Disposable requirement",module_node=child)
            TestCase.objects.create(project_id=target,code="TC-1",title="Disposable case",kind="ui",module_node=child)
            Defect.objects.create(project_id=target,code="BUG-1",title="Disposable defect",module_node=child)
            Requirement.objects.create(project_id=keep,code="REQ-1",title="Separate requirement")
            def db_check(fn):
                with ThreadPoolExecutor(max_workers=1) as pool:
                    return pool.submit(fn).result()
            with sync_playwright() as pw, pw.chromium.launch(executable_path=os.environ["PW_CHROMIUM_PATH"]) as browser:
                page=browser.new_page(locale="zh-CN",viewport={"width":1440,"height":950})
                page.add_init_script(f"localStorage.setItem('platform_current_project','{target}')")
                mode="denied"
                def route(r):
                    if r.request.url==base+"/api/projects/" and r.request.method=="GET" and mode!="live":
                        response=r.fetch()
                        data=response.json()
                        for item in data["projects"]:
                            if mode=="legacy":
                                item.pop("can_delete",None)
                            elif item["id"]==target:
                                item["can_delete"]=False
                        return r.fulfill(response=response,json=data)
                    return r.continue_() if r.request.url.startswith(base) or r.request.url.startswith("data:") else r.abort()
                page.route("**/*",route)
                errors=[];page.on("pageerror",lambda e:errors.append(str(e)))
                page.goto(base)
                button=page.get_by_test_id(f"project-delete-{target}")
                expect(button).to_be_visible(timeout=30000)
                expect(button).to_be_disabled()
                expect(page.get_by_test_id("project-delete-version-warning")).not_to_be_visible()
                mode="legacy";page.reload()
                expect(button).to_be_visible(timeout=30000)
                expect(button).to_be_disabled()
                expect(page.get_by_test_id("project-delete-version-warning")).to_be_visible()
                mode="live";page.reload()
                expect(button).to_be_visible(timeout=30000)
                expect(button).to_be_enabled()
                expect(page.get_by_test_id("project-delete-version-warning")).not_to_be_visible()
                print("PASS delete entry visible when denied/legacy, actionable warning, existing system superuser can manage historical project",flush=True)
                button.click()
                dialog=page.get_by_role("dialog",name="删除项目")
                impact=page.get_by_test_id("project-delete-impact")
                expect(impact).to_be_visible(timeout=25000)
                expect(impact).to_contain_text("功能模块")
                expect(dialog).to_contain_text("Disposable project")
                confirm=page.get_by_test_id("project-delete-confirm")
                expect(confirm).to_be_disabled()
                input=page.locator("[data-testid=project-delete-key] input,input[data-testid=project-delete-key]").first
                input.fill("DELETEUI")
                expect(confirm).to_be_disabled()
                page.get_by_test_id("project-delete-stopped").click()
                input.fill("wrong")
                expect(confirm).to_be_disabled()
                dialog.get_by_role("button",name="取消",exact=True).click()
                assert db_check(lambda: Project.objects.filter(pk=target).exists())
                print("PASS real preview, wrong key and missing confirmation blocked, cancel leaves project intact",flush=True)
                button.click()
                expect(impact).to_be_visible(timeout=25000)
                page.get_by_test_id("project-delete-stopped").click()
                input.fill("DELETEUI")
                expect(confirm).to_be_enabled()
                confirm.click()
                expect(button).not_to_be_visible(timeout=25000)
                expect(page.get_by_test_id(f"project-delete-{keep}")).to_be_visible()
                page.locator("aside.side").hover()
                expect(page.get_by_test_id("project-switcher")).to_contain_text("Separate project",timeout=25000)
                assert not db_check(lambda: Project.objects.filter(pk=target).exists())
                assert db_check(lambda: Requirement.objects.filter(project_id=keep,title="Separate requirement").exists())
                assert not db_check(lambda: ProductModule.objects.filter(project_id=target).exists())
                print("PASS confirmed deletion removes selected database records, changes current project, preserves the other project",flush=True)
                # Verify deletion of the last project leads to normal onboarding.
                page.get_by_test_id(f"project-delete-{keep}").click()
                expect(impact).to_be_visible(timeout=25000)
                page.get_by_test_id("project-delete-stopped").click()
                input.fill("KEEPUI")
                confirm.click()
                expect(page).to_have_url(base+"/onboarding",timeout=25000)
                assert not db_check(lambda: Project.objects.exists())
                assert not errors,errors
                print("PASS last project removed returns to onboarding; no browser errors",flush=True)
        finally:
            proc.terminate()
            try:proc.wait(timeout=6)
            except subprocess.TimeoutExpired:proc.kill()


if __name__=="__main__":
    main()
