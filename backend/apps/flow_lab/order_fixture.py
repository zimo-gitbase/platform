"""Disposable example application. This module never reads a test assertion or decision."""
import json
import sqlite3
import tempfile
import threading
from contextlib import closing, contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

PAGE = """<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<title>样例商店 · 订单</title>
<style>body{background:#f4f6f5;font:17px system-ui;color:#163529;max-width:660px;margin:60px auto}
main{background:white;padding:38px;border-radius:18px}button{font:inherit;color:white;background:#137350;
padding:11px 20px;margin:10px 8px 0 0;border-radius:8px;border:none}output{font-size:26px;font-weight:bold}
small{color:#63746b}hr{border:1px solid #edf0ed;margin:25px 0}</style>
<main><small>隔离样例 · 本地测试订单</small><h2>手工陶杯　¥ 36.00</h2>
<p>当前订单 <output id="state">未下单</output></p><hr>
<button data-action="create">提交订单</button><button data-action="pay">付款</button>
<button data-action="ship">发货</button><button data-action="cancel">取消订单</button>
<p id="notice" aria-live="polite"></p></main>
<script>
const labels={empty:"未下单",new:"待付款",paid:"已付款",shipped:"已发货",cancelled:"已取消"};
const state=document.querySelector("#state"), notice=document.querySelector("#notice");
let seq=0;
async function display(reply){
  const fresh=await (await fetch('/view')).json();
  state.textContent=labels[fresh.state];
  notice.textContent=reply.message;
  state.dataset.seq=++seq;
}
for (const b of document.querySelectorAll("button")) b.onclick=async()=>{
  const r=await fetch('/orders/'+b.dataset.action,{method:'POST'});
  await display(await r.json());
};
display({message:"库存、支付和退款均使用本地测试数据"});
</script></html>"""

BUILDS = ("reference", "stock", "double", "lost", "projection", "oversell")
ACTIONS = ("create", "pay", "ship", "cancel")


def snapshot(path):
    with closing(sqlite3.connect(path)) as db:
        state, = db.execute("SELECT coalesce((SELECT state FROM orders WHERE id=1),'empty')").fetchone()
        stock, = db.execute("SELECT units FROM inventory").fetchone()
        orders, = db.execute("SELECT count(*) FROM orders").fetchone()
        paid, = db.execute("SELECT coalesce(sum(amount),0) FROM payments").fetchone()
        count, amount = db.execute("SELECT count(*),coalesce(sum(amount),0) FROM refunds").fetchone()
    return {"state": state, "stock": stock, "orders": orders, "paid": paid, "refunds": count,
            "refunded": amount, "net": paid - amount}


def transition(db, action, slot, role, build, outage):
    """One inventory unit, two independent checkout slots, amounts in cents."""
    db.execute("BEGIN IMMEDIATE")
    row = db.execute("SELECT state FROM orders WHERE id=?", (slot,)).fetchone()
    state = row[0] if row else "empty"
    if role == "guest":
        return 403, state, "访客只读"
    if action == "create":
        if row:
            return 409, state, "订单已存在"
        minimum = -1 if build == "oversell" else 0
        updated = db.execute("UPDATE inventory SET units=units-1 WHERE units>?", (minimum,)).rowcount
        if not updated:
            return 409, state, "无库存"
        db.execute("INSERT INTO orders VALUES(?, 'new')", (slot,))
        return 201, "new", "已提交"
    if not row:
        return 404, state, "找不到订单"
    if action == "pay" and state == "new":
        db.execute("INSERT INTO payments VALUES(?, 3600)", (slot,))
        db.execute("UPDATE orders SET state='paid' WHERE id=?", (slot,))
        return 200, "paid", "已支付"
    if action == "ship" and state == "paid":
        db.execute("UPDATE orders SET state='shipped' WHERE id=?", (slot,))
        return 200, "shipped", "已出库"
    if action != "cancel" or state == "shipped":
        return 409, state, "当前状态不支持此操作"
    if state == "cancelled":
        if build == "double" and db.execute("SELECT 1 FROM payments WHERE id=?", (slot,)).fetchone():
            db.execute("INSERT INTO refunds VALUES(?,3600)", (slot,))
        return 200, state, "已取消，无需重复操作"
    if state == "paid" and outage:
        return 503, state, "退款服务暂不可用"
    if build == "lost":
        return 200, "cancelled", "取消成功"
    if state == "paid":
        db.execute("INSERT INTO refunds VALUES(?,3600)", (slot,))
    if build != "stock":
        db.execute("UPDATE inventory SET units=units+1")
    if build == "projection":
        db.execute("UPDATE display SET override='cancelled'")
    else:
        db.execute("UPDATE orders SET state='cancelled' WHERE id=?", (slot,))
    return 200, "cancelled", "已取消"


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, status, body):
        html = isinstance(body, str)
        raw = (body if html else json.dumps(body, ensure_ascii=False)).encode()
        self.send_response(status)
        self.send_header("Content-Type", ("text/html" if html else "application/json") + "; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        if self.path == "/":
            return self.reply(200, PAGE)
        if self.path == "/view":
            with closing(sqlite3.connect(self.server.path)) as db:
                state, = db.execute("SELECT coalesce(override,(SELECT state FROM orders WHERE id=1),'empty') FROM display").fetchone()
            return self.reply(200, {"state":state})
        self.reply(404, {})

    def do_POST(self):
        action = self.path.removeprefix("/orders/")
        if action not in ACTIONS or self.path != "/orders/" + action:
            return self.reply(404, {})
        slot = 2 if self.headers.get("X-Sample-Slot") == "2" else 1
        with closing(sqlite3.connect(self.server.path, timeout=5)) as db, db:
            status, state, message = transition(db, action, slot, self.server.role, self.server.build,
                                                self.server.outage)
        return self.reply(status, {"state": state, "message": message})


@contextmanager
def shop(build):
    if build not in BUILDS:
        raise ValueError("未知样例版本")
    with tempfile.TemporaryDirectory(prefix="order-fixture-") as directory:
        path = Path(directory) / "store.db"
        with closing(sqlite3.connect(path)) as db, db:
            db.executescript("""
                CREATE TABLE inventory(units integer);
                INSERT INTO inventory VALUES(1);
                CREATE TABLE orders(id integer primary key,state text);
                CREATE TABLE payments(id integer primary key,amount integer);
                CREATE TABLE refunds(id integer,amount integer);
                CREATE TABLE display(override text);
                INSERT INTO display VALUES(NULL);
            """)
        with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
            server.path, server.role, server.build, server.outage = path, "buyer", build, False
            thread = threading.Thread(target=server.serve_forever, args=(0.03,), daemon=True)
            thread.start()
            try:
                yield server
            finally:
                server.shutdown()
                thread.join()
