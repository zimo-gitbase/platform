"""Exercise the actual compiled browser runner on two disposable loopback origins."""
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
from threading import Thread

ROOT=Path(__file__).resolve().parents[3]


@contextmanager
def site(requests,other=""):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            requests.append(("POST",self.path))
            self.send_response(204)
            self.end_headers()

        def do_GET(self):
            requests.append(("GET",self.path))
            if self.path=="/jump":
                self.send_response(302)
                self.send_header("Location",other+"/redirected")
                self.end_headers()
                return
            self.send_response(200)
            self.send_header("Content-Type","text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(f"""<h1>Start</h1><script>
                fetch('/api/write',{{method:'POST'}}).catch(()=>{{}})
                fetch('/api/read').catch(()=>{{}})
                fetch('{other}/other').catch(()=>{{}})
                fetch('/jump').catch(()=>{{}})
                </script>""".encode() if self.path=="/" else b"ok")
    with ThreadingHTTPServer(("127.0.0.1",0),Handler) as server:
        Thread(target=server.serve_forever,daemon=True).start()
        try:
            yield f"http://127.0.0.1:{server.server_port}"
        finally:
            server.shutdown()


if __name__=="__main__":
    calls,other=[],[]
    elements = ROOT/"backend/apps/elements"
    with TemporaryDirectory() as temp, site(other) as second, site(calls,second) as start:
        cfg=Path(temp)/"cfg.json"
        cfg.write_text(json.dumps(dict(start_url=start,discovery_read_only=True,max_depth=0,
            extract_js_source=(elements/"extract.js").read_text(),
            clickables_js_source=(elements/"clickables.js").read_text())))
        env={k:v for k,v in os.environ.items() if k in ("PATH","HOME","TMPDIR","PW_CHROMIUM_PATH","PLAYWRIGHT_BROWSERS_PATH")}
        if shutil.which("chromium"):
            env.setdefault("PW_CHROMIUM_PATH",shutil.which("chromium"))
        p=subprocess.run(["node",str(ROOT/"runner/dist/crawl.js"),str(cfg)],capture_output=True,
                         timeout=45,check=True,text=True,env=env)
        events=[json.loads(line) for line in p.stdout.splitlines() if line.startswith("{")]
        assert not other and ("GET","/api/read") in calls and all(m=="GET" for m,_ in calls), (calls,other)
        assert sum("__blocked__" in e for e in events)>=3
        assert any(e.get("path")=="/api/read" and e.get("status")==200 for e in events)
        assert not any(e.get("path")=="/api/write" for e in events)
        print("读取已记录，写请求、跨源请求与跨源重定向未抵达目标")
