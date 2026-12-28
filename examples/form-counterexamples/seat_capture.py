"""Use a separate application to collect real UI/API readings with no storage adapter."""
import argparse
from contextlib import ExitStack
from pathlib import Path
import os
import shutil
import sys
from threading import Thread

from playwright.sync_api import sync_playwright
from observations import capture, save

sys.path.insert(0,str(Path(__file__).resolve().parent.parent/"seat-review"))
from fixture import fixture


def record(path):
    with fixture() as server, ExitStack() as stack:
        thread=Thread(target=server.serve_forever, daemon=True)
        thread.start()
        stack.callback(thread.join)
        stack.callback(server.shutdown)
        origin=f"http://127.0.0.1:{server.server_port}"
        pw=stack.enter_context(sync_playwright())
        browser=pw.chromium.launch(executable_path=os.environ.get("CHROMIUM_PATH") or shutil.which("chromium"))
        stack.callback(browser.close)
        page=browser.new_page(service_workers="block")
        page.route("**/*",lambda r: r.continue_() if r.request.url.startswith(origin+"/") else r.abort())
        rows=[]
        for slot,label in [("available","下午场"),("full","上午场")]:
            page.goto(origin+"/")
            def read_ui(current):
                visible=current.locator(f'output[data-slot="{slot}"]').inner_text(timeout=5000)
                return {"view":current.locator("h1").inner_text(),"state":visible,
                        "按钮可用":current.get_by_role("button",name="预订",exact=True).is_enabled()}

            def read_api(payload):
                raw=payload["availability"]
                return {"availability":raw, "state":{"open":"可预订","full":"已满"}[raw]}

            rows.append(capture(page,key=slot,title=label+"场次状态",role="访客",action="查看场次",
                inputs={"场次":label},perform=lambda:page.get_by_role("button",name=label).click(),
                matches=lambda r:r.url==origin+"/api/sessions/"+slot,
                api_fields=read_api,ui_fields=read_ui))
        save(path,rows)


if __name__=="__main__":
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--output", type=Path, required=True)
    record(cli.parse_args().output)
