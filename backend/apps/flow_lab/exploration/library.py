"""A local equipment library. Deliberately contains no test paths or assertion data."""
from contextlib import closing, contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
import json
import sqlite3


HTML = """<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<title>灯塔 · 社区器材室</title>
<style>
body{margin:8% auto;max-width:620px;background:#e7eeed;color:#183b39;font:18px system-ui}
main{padding:34px;border-radius:16px;background:white}h1{font-size:26px}
button{margin:12px 8px 0 0;padding:10px 16px;border-radius:7px;background:#156657;color:white;
font:inherit;border:0}button:disabled{opacity:.35}aside{color:#547372}output{color:#0d735a}
</style>
<main><aside>灯塔 · 社区器材室</aside><h1></h1>
<p>便携式投影仪 / 01　<output></output></p><nav></nav><p id="notice"></p></main>
<script>
let seq = 0
async function show(response) {
  const data=await response.json()
  document.querySelector('h1').textContent=data.view
  const status=document.querySelector('output')
  status.textContent=data.state
  const menu=document.querySelector('nav')
  menu.replaceChildren()
  for (const [label,path] of data.buttons) {
    const button=document.createElement('button')
    button.textContent=label
    button.disabled=!path
    button.onclick=async()=>show(await fetch('/desk/'+path,{method:'POST'}))
    menu.appendChild(button)
  }
  document.querySelector('#notice').textContent=data.message
  status.dataset.seq=++seq
}
fetch('/desk').then(show)
</script></html>"""


def snapshot(path):
    with closing(sqlite3.connect(path)) as db:
        state, count, returns = db.execute("SELECT status, available, returns FROM device").fetchone()
    return {"state": state, "available": count, "returns": returns}


def audit(path):
    with closing(sqlite3.connect(path)) as db:
        event, state = db.execute("SELECT action, result FROM audit ORDER BY rowid DESC LIMIT 1").fetchone()
    return {"event": event, "state": state}


def controls(view, state):
    if view == "器材架":
        return [["查看详情", "details"], ["维修登记", None]]
    if view == "器材详情":
        return [["借用器材", "take" if state == "可借" else None], ["回到器材架", "home"]]
    if view == "借用凭证":
        return [["打开归还单", "form"], ["回到器材架", "home"]]
    if view == "归还单":
        return [["确认归还", "give"], ["返回凭证", "receipt"]]
    return [["回到器材架", "home"]]


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def send(self, status, body):
        html = isinstance(body, str)
        data = (body if html else json.dumps(body, ensure_ascii=False)).encode()
        self.send_response(status)
        self.send_header("Content-Type", ("text/html" if html else "application/json") + "; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def screen(self, status=200, message="", state=None):
        state = state or snapshot(self.server.path)["state"]
        view = self.server.view
        self.send(status, {"view": view, "state": state, "buttons": controls(view, state), "message": message})

    def do_GET(self):
        if self.path == "/":
            return self.send(200, HTML)
        if self.path == "/desk":
            return self.screen()
        self.send(404, {})

    def do_POST(self):
        app = self.server
        verb = self.path.removeprefix("/desk/")
        status, message = 200, ""
        with closing(sqlite3.connect(app.path)) as db, db:
            current, = db.execute("SELECT status FROM device").fetchone()
            reported = current
            if not self.path.startswith("/desk/") or verb not in [path for _, path in controls(app.view, current)]:
                status, message = 409, "此操作不可用"
            elif verb == "take":
                if app.role != "会员":
                    status, message = 403, "仅会员可借用"
                else:
                    db.execute("UPDATE device SET status='借用中', available=0")
                    reported, app.view = "借用中", "借用凭证"
            elif verb == "give":
                # In the original build only the availability counter is committed.
                db.execute("UPDATE device SET available=1, returns=returns+1")
                if app.corrected:
                    db.execute("UPDATE device SET status='已归还'")
                reported, app.view = "已归还", "归还结果"
            else:
                app.view = {"home": "器材架", "details": "器材详情", "form": "归还单", "receipt": "借用凭证"}[verb]
            db.execute("INSERT INTO audit VALUES(?,?)", (verb, reported))
        self.screen(status, message, reported)


@contextmanager
def library(role, corrected):
    with TemporaryDirectory(prefix="equipment-") as folder:
        path = Path(folder) / "library.sqlite3"
        with closing(sqlite3.connect(path)) as db, db:
            db.executescript("""
                CREATE TABLE device(status TEXT, available INTEGER, returns INTEGER);
                INSERT INTO device VALUES('可借',1,0);
                CREATE TABLE audit(action TEXT,result TEXT);
            """)
        with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
            server.role, server.view = role, "器材架"
            server.path, server.corrected = path, corrected
            worker = Thread(target=server.serve_forever, args=(0.02,), daemon=True)
            worker.start()
            try:
                yield server
            finally:
                server.shutdown()
                worker.join()
