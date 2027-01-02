"""Real Django + Chromium test: preview, cancel, confirm, project isolation.

Uses only a brand new disposable SQLite database, never real project data.
"""
import importlib.util
import os
import pathlib
import re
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



def contrast_ratio(foreground, background):
    def luminance(css):
        parts = [float(x) for x in re.findall(r"[\d.]+", css)]
        assert len(parts) == 3 or (len(parts) == 4 and parts[3] == 1), css
        linear = [x / 255 for x in parts[:3]]
        return sum(w * (v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4)
                   for w, v in zip((0.2126, 0.7152, 0.0722), linear))
    a, b = sorted((luminance(foreground), luminance(background)))
    return (b + 0.05) / (a + 0.05)


def readable_surface(locator, *, minimum=4.5):
    colors = locator.evaluate("""el => {
      const style = getComputedStyle(el)
      return {fg: style.color, bg: style.backgroundColor, opacity: style.opacity}
    }""")
    assert colors["opacity"] == "1", colors
    ratio = contrast_ratio(colors["fg"], colors["bg"])
    assert ratio >= minimum, (ratio, colors)
    return round(ratio, 2)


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
            from apps.projects.models import ProductModule, Project, ApiFuzzRun
            # Historical project was created by a different owner. The actual
            # local operator is an existing platform superuser, not elevated
            # by the deletion endpoint.
            old_owner=get_user_model().objects.create(username="historical-owner")
            operator=get_user_model().objects.get(username="steven")
            operator.is_superuser=True
            operator.save(update_fields=["is_superuser"])
            # Legacy keys may contain invisible trailing whitespace. The old
            # typed-key equality check never enabled for the visible text.
            legacy_key = "abc "
            Project.objects.filter(pk=target).update(owner=old_owner, key=legacy_key, active_key=legacy_key)
            from apps.requirements_mgmt.models import Requirement
            from apps.testcases.models import TestCase
            from apps.defects.models import Defect
            from apps.elements.models import CrawlJob
            parent=ProductModule.objects.create(project_id=target,name="Parent",path="Parent",stable_key="parent")
            child=ProductModule.objects.create(project_id=target,parent=parent,name="Child",path="Parent/Child",stable_key="child")
            Requirement.objects.create(project_id=target,code="REQ-1",title="Disposable requirement",module_node=child)
            TestCase.objects.create(project_id=target,code="TC-1",title="Disposable case",kind="ui",module_node=child)
            Defect.objects.create(project_id=target,code="BUG-1",title="Disposable defect",module_node=child)
            Requirement.objects.create(project_id=keep,code="REQ-1",title="Separate requirement")
            for _ in range(2):ApiFuzzRun.objects.create(project_id=target,base_url="http://127.0.0.1:9999",status="running")
            crawl=CrawlJob.objects.create(project_id=target,start_url="http://127.0.0.1:9999/",status="running")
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
                # Reproduce permission-disabled text and the real teleported
                # Element Plus tooltip. Test both themes; do not merely check CSS tokens.
                assert page.locator("html").get_attribute("data-theme") == "dark"
                button.locator("..").hover()
                tooltip = page.get_by_role("tooltip").filter(has_text="仅项目所有者或系统超级管理员可以删除")
                expect(tooltip).to_be_visible(timeout=10000)
                expect(tooltip).to_have_css("opacity", "1", timeout=10000)
                dark_button_ratio = readable_surface(button)
                dark_tip_ratio = readable_surface(tooltip)
                page.locator("button.theme-btn").click()
                expect(page.locator("html")).to_have_attribute("data-theme", "light")
                button.locator("..").hover()
                expect(tooltip).to_be_visible(timeout=10000)
                expect(tooltip).to_have_css("opacity", "1", timeout=10000)
                light_tip_ratio = readable_surface(tooltip)
                expect(button).to_be_disabled()
                page.locator("button.theme-btn").click()
                expect(page.locator("html")).to_have_attribute("data-theme", "dark")
                print(f"PASS rendered contrast: dark disabled {dark_button_ratio}:1; dark tooltip {dark_tip_ratio}:1; light tooltip {light_tip_ratio}:1", flush=True)
                mode="legacy";page.reload()
                expect(button).to_be_visible(timeout=30000)
                expect(button).to_be_disabled()
                expect(page.get_by_test_id("project-delete-version-warning")).to_be_visible()
                mode="live";page.reload()
                expect(button).to_be_visible(timeout=30000)
                expect(button).to_be_enabled()
                expect(page.get_by_test_id("project-delete-version-warning")).not_to_be_visible()
                print("PASS delete entry visible when denied/legacy, actionable warning, existing system superuser can manage historical project",flush=True)
                page.goto(base+f"/test-mgmt/{target}/requirements")
                expect(page.get_by_role("tab",name="需求管理 (1)")).to_be_visible(timeout=25000)
                page.goto(base)
                expect(button).to_be_enabled(timeout=25000)
                button.click()
                dialog=page.get_by_role("dialog",name="删除项目")
                impact=page.get_by_test_id("project-delete-impact")
                expect(impact).to_be_visible(timeout=25000)
                expect(impact).to_contain_text("功能模块")
                expect(dialog).to_contain_text("Disposable project")
                confirm=page.get_by_test_id("project-delete-confirm")
                expect(confirm).to_be_disabled()
                expect(page.get_by_test_id("project-delete-disabled-reason")).to_contain_text("请先停止任务")
                stop=page.get_by_test_id("project-stop-tasks")
                expect(stop).to_be_enabled()
                expect(dialog).to_contain_text("接口 Fuzz")
                expect(dialog).to_contain_text("页面元素采集")
                expect(dialog).to_contain_text("Runner 当前不可核对")
                # Reject stopping: no task status or project state changes.
                stop.click()
                page.get_by_role("button",name="取消",exact=True).last.click()
                assert db_check(lambda: ApiFuzzRun.objects.filter(project_id=target,status="running").count())==2
                assert db_check(lambda: CrawlJob.objects.get(pk=crawl.pk).status)=="running"
                expect(confirm).to_be_disabled()
                # Explicitly agree to stop, independently of later deletion.
                stop.click()
                page.get_by_role("button",name="同意终止",exact=True).click()
                expect(page.get_by_test_id("project-stop-results")).to_be_visible(timeout=25000)
                assert db_check(lambda: ApiFuzzRun.objects.filter(project_id=target,status="cancelled").count())==2
                assert db_check(lambda: CrawlJob.objects.get(pk=crawl.pk).cancel_requested)
                assert db_check(lambda: CrawlJob.objects.get(pk=crawl.pk).status)=="cancelled"
                assert db_check(lambda: Project.objects.filter(pk=target).exists())
                expect(confirm).to_be_disabled()
                print("PASS user separately approves termination; two historical Fuzz records cancelled, project still visible",flush=True)
                expect(page.get_by_test_id("project-delete-disabled-reason")).to_contain_text("请勾选")
                checkbox = page.get_by_test_id("project-delete-stopped")
                expect(checkbox).to_be_enabled()
                checkbox.click()
                expect(confirm).to_be_enabled()
                # The visible project identifier is abc but its actual stored key
                # includes a trailing space. No manual input is required.
                expect(page.get_by_test_id("project-delete-key")).not_to_be_visible()
                assert checkbox.evaluate("el => el.scrollWidth <= el.clientWidth + 1")
                dialog.get_by_role("button",name="取消",exact=True).click()
                assert db_check(lambda: Project.objects.filter(pk=target).exists())
                print("PASS explicit second confirmation enabled for legacy identifier; cancelling keeps project",flush=True)
                button.click()
                expect(impact).to_be_visible(timeout=25000)
                expect(confirm).to_be_disabled()
                checkbox.click()
                expect(confirm).to_be_enabled()
                # The server continues to reject a stale signed snapshot even
                # after the checkbox and final click.
                db_check(lambda: Requirement.objects.create(project_id=target,code="REQ-2",title="Concurrent change"))
                confirm.click()
                expect(page.get_by_test_id("project-delete-error")).to_contain_text("请重新检查",timeout=25000)
                expect(confirm).to_be_disabled()
                assert db_check(lambda: Project.objects.filter(pk=target).exists())
                dialog.get_by_role("button",name="重新检查",exact=True).click()
                expect(impact).to_be_visible(timeout=25000)
                expect(confirm).to_be_disabled()
                checkbox.click()
                expect(confirm).to_be_enabled()
                with page.expect_request(lambda r: r.method=="POST" and r.url==base+f"/api/projects/{target}/delete") as sent:
                    confirm.click()
                assert sent.value.post_data_json["confirm_key"]==legacy_key
                print("PASS stale signed preview rejected; refreshed explicit confirmation sends exact historical key",flush=True)
                expect(button).not_to_be_visible(timeout=25000)
                expect(page.get_by_test_id(f"project-delete-{keep}")).to_be_visible()
                page.locator("aside.side").hover()
                expect(page.get_by_test_id("project-switcher")).to_contain_text("Separate project",timeout=25000)
                assert not db_check(lambda: Project.objects.filter(pk=target).exists())
                assert db_check(lambda: Project.all_objects.filter(pk=target,deleted_at__isnull=False).exists())
                assert db_check(lambda: Requirement.all_objects.filter(project_id=target,title="Disposable requirement").exists())
                assert not db_check(lambda: Requirement.objects.filter(project_id=target).exists())
                assert db_check(lambda: Requirement.objects.filter(project_id=keep,title="Separate requirement").exists())
                assert db_check(lambda: ProductModule.all_objects.filter(project_id=target).count())==2
                assert not db_check(lambda: ProductModule.objects.filter(project_id=target).exists())
                # An old direct page URL must not expose archived project data.
                response=requests.get(base+f"/api/projects/{target}/requirements/",timeout=10)
                assert response.status_code==404
                paths=page.evaluate("JSON.parse(sessionStorage.getItem('platform_footprint_tabs_v1') || '[]').map(x=>x.path)")
                assert not any(path.startswith(f"/test-mgmt/{target}/") for path in paths),paths
                print("PASS confirmed soft deletion hides all selected records and changes current project; original database records retained",flush=True)
                # Verify deletion of the last project leads to normal onboarding.
                page.get_by_test_id(f"project-delete-{keep}").click()
                expect(impact).to_be_visible(timeout=25000)
                page.get_by_test_id("project-delete-stopped").click()
                confirm.click()
                expect(page).to_have_url(base+"/onboarding",timeout=25000)
                assert not db_check(lambda: Project.objects.exists())
                assert db_check(lambda: Project.all_objects.filter(deleted_at__isnull=False).count())==2
                created=requests.post(base+"/api/projects/",json={"key":legacy_key,"name":"Clean slate"},timeout=10)
                assert created.status_code==201,created.content
                new_id=created.json()["id"]
                assert new_id!=target and not db_check(lambda: Requirement.objects.filter(project_id=new_id).exists())
                assert not errors,errors
                print("PASS last project removed returns to onboarding; no browser errors",flush=True)
        finally:
            proc.terminate()
            try:proc.wait(timeout=6)
            except subprocess.TimeoutExpired:proc.kill()


if __name__=="__main__":
    main()
