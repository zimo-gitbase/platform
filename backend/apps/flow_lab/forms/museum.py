"""Disposable group booking service. Browser and storage are read independently."""
import json
import sqlite3
from contextlib import closing, contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread

STYLE = """<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>星港 · 科技馆</title>
<style>body{background:#f3eee3;color:#192d41;max-width:660px;margin:8vh auto;font:18px system-ui}
main,dialog{border:0;border-radius:20px;background:#fff;padding:32px;color:#192d41}
label{display:grid;gap:9px;margin:20px 0}label[hidden]{display:none}input,select,button{padding:12px;
font:inherit;border:1px solid #b5c5cf;border-radius:8px}button{background:#155873;color:#fff}
dialog::backdrop{background:#0b212f88}small{color:#476378}b{font-size:24px}</style>
<main><small>星港科技馆　/　团体参观</small>"""

FORM = STYLE + """
<h1>预约参观</h1>
<form>
<label>参观时段<select name="时段"><option>上午</option><option>下午</option></select></label>
<label hidden>到馆方式<select name="交通" disabled><option>自行</option><option>接驳</option></select></label>
<label>参观人数<input name="人数" type="number" required min="1" max="6" step="1"></label>
<button>核对预约</button>
</form></main>
<dialog><h2>核对参观信息</h2><p id="info"></p><p>预约 <b data-count></b> 人</p>
<button data-choice="confirm">确认预约</button> <button data-choice="cancel">取消预约</button></dialog>
<script>
const form=document.querySelector('form'), [slot, travel]=form.querySelectorAll('select')
slot.onchange=()=>{travel.disabled=travel.parentElement.hidden=slot.value!=='下午'}
const post=async(path,body)=> (await fetch(path,{method:'POST',headers:{'Content-Type':'application/json'},
 body:JSON.stringify(body)})).json()
form.onsubmit=async e=>{
 e.preventDefault()
 const data=await post('/preview',Object.fromEntries(new FormData(form)))
 if(data.error){document.body.textContent=data.error;return}
 document.querySelector('#info').textContent=data.时段+' · '+data.交通
 document.querySelector('b').textContent=data.人数
 document.querySelector('dialog').showModal()
}
document.querySelectorAll('dialog button').forEach(b=>b.onclick=async()=>{
 await post('/'+b.dataset.choice,{})
 location.assign('/receipt')
})
</script></html>"""


def snapshot(path):
    with closing(sqlite3.connect(path)) as db:
        count, total = db.execute("SELECT count(*),coalesce(sum(size),0) FROM bookings").fetchone()
        seats, = db.execute("SELECT remaining FROM slots").fetchone()
    return {"state":"已预约" if count else "未预约", "人数":total, "余位":seats, "预约单":count}


class Desk(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def send(self, body, status=200):
        html = isinstance(body, str)
        payload = (body if html else json.dumps(body, ensure_ascii=False)).encode()
        self.send_response(status)
        self.send_header("Content-Type", ("text/html" if html else "application/json") + "; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(payload)

    def do_GET(self):
        if self.path == "/":
            return self.send(FORM)
        if self.path == "/receipt":
            row = snapshot(self.server.path)
            return self.send(STYLE + f"""<h1>预约凭证</h1><output>{row['state']}</output>
                <p>凭证人数　<b data-count>{row['人数']}</b></p>
                <p>本场余位　<span data-free>{row['余位']}</span></p></main></html>""")
        self.send({},404)

    def do_POST(self):
        app = self.server
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.path == "/preview":
            slot, travel = body.get("时段"), body.get("交通","自行")
            size = int(body.get("人数") or 0)
            if slot not in ("上午","下午") or travel not in ("自行","接驳") or not 1 <= size <= 6:
                return self.send({"error":"请重新核对预约"},422)
            app.draft = {"时段":slot, "交通":travel, "人数":size}
            return self.send(dict(app.draft, state="未预约"))
        if not app.draft or self.path not in ("/confirm", "/cancel"):
            return self.send({},409)
        draft, app.draft = app.draft, None
        if self.path == "/cancel":
            return self.send({"state":"未预约", "人数":0})
        size = draft["人数"]
        # The original size conversion drops one attendee for large shuttle parties.
        saved = size - int(not app.corrected and draft["交通"] == "接驳" and size >= 5)
        with closing(sqlite3.connect(app.path)) as db, db:
            db.execute("INSERT INTO bookings VALUES(?)", (saved,))
            db.execute("UPDATE slots SET remaining=remaining-?", (size,))
        self.send({"state":"已预约", "人数":size},201)


@contextmanager
def museum(corrected=False):
    with TemporaryDirectory(prefix="visits-") as folder:
        path = Path(folder) / "visits.sqlite3"
        with closing(sqlite3.connect(path)) as db:
            db.executescript("""CREATE TABLE bookings(size INTEGER);
                CREATE TABLE slots(remaining INTEGER); INSERT INTO slots VALUES(10);""")
        with ThreadingHTTPServer(("127.0.0.1",0), Desk) as server:
            server.path, server.corrected, server.draft = path, corrected, None
            worker = Thread(target=server.serve_forever,args=(0.02,),daemon=True)
            worker.start()
            try:
                yield server
            finally:
                server.shutdown()
                worker.join()
