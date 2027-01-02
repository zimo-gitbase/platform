"""Verify a separate real product against an independently selected manual navigation oracle.

Run against an already launched *separate* application. Oracle JSON supplies only
entry title and manually selected expected URL paths/title, never discovery actions.
It is not input to the Platform's discovery algorithm or persisted as project data.
"""
import importlib.util
import json
import os
import pathlib
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit

spec=importlib.util.spec_from_file_location("workflow", pathlib.Path(__file__).with_name("browser-workflow-acceptance.py"))
workflow=importlib.util.module_from_spec(spec);spec.loader.exec_module(workflow)
ROOT=workflow.ROOT

def run(target, oracle_file, steps):
    import requests
    from playwright.sync_api import sync_playwright,expect
    oracle=json.loads(pathlib.Path(oracle_file).read_text())
    expected=oracle["pages"]
    target_origin=f"{urlsplit(target).scheme}://{urlsplit(target).netloc}"
    assert len(expected)>=steps and target_origin.startswith("http://127.0.0.1:")
    with TemporaryDirectory(prefix="independent-workflow-") as td:
        temp=pathlib.Path(td);db=temp/"clean.sqlite";workflow.setup(db)
        pp,rp=workflow.port(),workflow.port()
        base=f"http://127.0.0.1:{pp}";runner=f"http://127.0.0.1:{rp}"
        assert target_origin not in (base,runner)
        os.environ.update(EXECUTOR_TS_URL=runner,EXECUTOR_TS_TOKEN="independent-acceptance")
        procs=[]
        try:
            procs.append(subprocess.Popen([sys.executable,str(ROOT/"tools/browser-workflow-acceptance.py"),"serve",str(db),str(pp)],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL))
            procs.append(subprocess.Popen(["node","dist/server.js"],cwd=ROOT/"runner",env={**os.environ,"PORT":str(rp),"RUNNER_TOKEN":"independent-acceptance"},stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL))
            workflow.ready(base+"/api/health/");workflow.ready(runner+"/health");workflow.ready(target)
            pid=requests.post(base+"/api/projects/",json={"name":"Independent SUT (disposable)","key":"EXTERNAL"},timeout=10).json()["id"]
            import django;django.setup()
            from apps.projects.models import Project
            from apps.aimaster.harness import MasterSession,_execute_with_gate
            from apps.core.llm_config import get_global_llm_config
            owner=Project.objects.get(pk=pid).owner_id
            sess=MasterSession("independent",pid,"independent SUT navigation",operator_id=owner)
            sess.policy.granted_all=True  # isolated DB, read-only target and explicit acceptance
            def master(name,args):
                with ThreadPoolExecutor(max_workers=1) as pool:
                    return pool.submit(_execute_with_gate,sess,"independent-check",name,args).result()
            with sync_playwright() as pw,pw.chromium.launch(executable_path=os.environ["PW_CHROMIUM_PATH"]) as browser:
                # Independent browser and manual links; the oracle is NOT given to Master.
                manual=browser.new_page(viewport={"width":1280,"height":800},locale="en-US")
                manual.route("**/*",lambda r:r.continue_() if r.request.url.startswith(target_origin+"/") or r.request.url.startswith("data:") else r.abort())
                manual.goto(target,wait_until="domcontentloaded")
                expect(manual.locator("a[href='"+next(iter(expected))+"']").first).to_be_visible(timeout=90000)
                expect(manual).to_have_title(oracle["entry_title"],timeout=20000)
                manual_observed={}
                for route,label in expected.items():
                    link=manual.locator("a[href='"+route+"']").first
                    expect(link).to_be_attached(timeout=20000)
                    link.click(timeout=30000)
                    expect(manual.locator("h1").first).to_have_text(label,timeout=30000)
                    assert urlsplit(manual.url).path==route
                    manual_observed[route]=label
                print(json.dumps({"independent_manual_oracle":manual_observed},ensure_ascii=False),flush=True)
                manual.close()
                ui=browser.new_page(viewport={"width":1440,"height":950})
                ui.add_init_script(f"localStorage.setItem('platform_current_project','{pid}')")
                ui.route("**/*",lambda r:r.continue_() if r.request.url.startswith(base) or r.request.url.startswith("data:") else r.abort())
                errors=[];ui.on("pageerror",lambda e:errors.append(str(e)))
                ui.goto(base+f"/test-mgmt/{pid}/requirements")
                ui.get_by_test_id("tm-browser-workspace").click()
                ui.locator("[data-testid=browser-url] input,input[data-testid=browser-url]").first.fill(target)
                ui.get_by_test_id("browser-open").click()
                screen=ui.get_by_test_id("browser-screen");expect(screen).to_be_visible(timeout=60000)
                sid=ui.get_by_test_id("browser-session-id").inner_text().strip()
                data=master("browser_latest",{"session_id":sid});assert data.get("ok"),data
                state=data["state"];assert state["title"]==oracle["entry_title"],state["title"]
                assert state["url"].startswith(target_origin+"/")
                # Actual Platform UI starts discovery; subsequent calls use the Master dispatcher.
                ui.get_by_test_id("browser-discover").click()
                ui.wait_for_function("(r)=>document.querySelector('.bw-bar')?.innerText.includes('快照 '+r+' ·')",arg=state["revision"]+1,timeout=40000)
                state=master("browser_latest",{"session_id":sid})["state"]
                print(json.dumps({"first_step":state["url"],"title":state["title"],"headings":state["headings"],"controls":[(c["label"],c["href"],c["auto_safe"],c["nav_scope"]) for c in state["controls"][:12]]},ensure_ascii=False),flush=True)
                actual=[(urlsplit(state["url"]).path,state.get("primary_headings",[]))]
                for _ in range(steps-1):
                    result=master("browser_action",{"session_id":sid,"revision":state["revision"],"action":"discover"})
                    assert result.get("ok"),str(result)[:500]
                    assert result["discovery"]["status"]=="observed",result["discovery"]
                    state=result["state"];assert state["session_id"]==sid
                    assert result["event"]["automatic_discovery"] and result["event"]["assertion_result"]=="not_checked"
                    assert result["event"]["to_page"]["screenshot_sha256"]
                    actual.append((urlsplit(state["url"]).path,state.get("primary_headings",[])))
                print(json.dumps({"autonomous_link_steps":actual,"model_decided":False},ensure_ascii=False),flush=True)
                assert len({route for route,_ in actual})==steps
                for route,headings in actual:
                    assert route in manual_observed and manual_observed[route] in headings,(route,headings)
                preview=master("browser_modules_preview",{"session_id":sid})
                assert preview.get("ok"),preview
                candidates=preview["candidates"]
                print(json.dumps({"candidates":[{"name":n["name"],"url":n["evidence"]["observation"]["url"],"parent":n["parent_key"],"kind":n["kind"]} for n in candidates]},ensure_ascii=False),flush=True)
                assert len(candidates)==steps+1,[(x["name"],x["kind"]) for x in candidates]
                for c in candidates:
                    # Independent oracle is persistent global nav; categories that do not
                    # navigate into real pages are not fabricated as extra parent nodes.
                    route=urlsplit(c["evidence"]["observation"]["url"]).path
                    assert c["kind"]=="page" and c["parent_key"] is None,(route,c["name"],c["parent_key"])
                    if route!="/":assert c["name"]==manual_observed[route].replace("/","／"),(c["name"],manual_observed[route])
                saved=master("browser_modules_capture",{"session_id":sid,"revision":preview["revision"]})
                assert saved.get("ok"),saved
                second=master("browser_modules_capture",{"session_id":sid,"revision":preview["revision"]})
                assert {x["id"] for x in saved["modules"]}=={x["id"] for x in second["modules"]}
                assert len(requests.get(base+f"/api/projects/{pid}/product-modules",timeout=10).json()["modules"])==steps+1
                cfg=get_global_llm_config()
                vision_configured=all(cfg.get(k) for k in ("api_key","api_base","model"))
                # Never transmit screenshots externally from this acceptance harness.
                if not vision_configured:
                    vision=master("browser_visual",{"session_id":sid,"question":"Describe this screenshot"})
                    assert vision.get("vision_called") is False
                assert not errors,errors
                result={"passed":True,"independent_target":target,"manual_checked_pages":len(manual_observed),
                        "automatically_clicked_and_matched":steps,"module_parent_matches":steps+1,
                        "duplicate_catalog_ids":False,"vision_configured":bool(vision_configured),
                        "vision_called":False,"actual_model_autonomy_verified":False,"full_site_coverage_verified":False,
                        "page_errors":errors}
                print(json.dumps(result,ensure_ascii=False),flush=True)
                master("browser_close",{"session_id":sid})
        finally:
            for p in reversed(procs):
                p.terminate()
                try:p.wait(timeout=6)
                except subprocess.TimeoutExpired:p.kill()

if __name__=="__main__":
    if len(sys.argv)!=4:raise SystemExit("Usage: independent-browser-acceptance.py <local target URL> <manual oracle JSON> <steps>")
    run(sys.argv[1],sys.argv[2],int(sys.argv[3]))
