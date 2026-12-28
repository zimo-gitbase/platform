"""Disposable ticket desk: concurrent sales, a refund queue and a separate ledger.

All identities, actions and sums are fixed synthetic fixtures; nothing connects
to real ticketing or financial services. The paired requests rendezvous *at the
server* to produce an observable overlap of request lifetimes. This is not a
claim that SQLite executes two writes simultaneously.

A queue worker commits a credit to a second database before the desk can
acknowledge it. The first acknowledgement is deliberately dropped. The observed
implementation credits the same event again on redelivery. The corrected
implementation makes the credit idempotent on the event identifier. The public
receipt is not calculated from the ledger. Actual records, including an
unfinished delivery, can therefore contradict what the screen reports.
"""
from contextlib import closing, contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
from queue import Queue
import sqlite3
from tempfile import TemporaryDirectory
from threading import Barrier, BrokenBarrierError, Event, Lock, Thread
from time import monotonic_ns, sleep


TICKET = "T1"
PRICE_CENTS = 3600
REFUND = "refund-T1"
BUY_IDS = ("buy-A", "buy-B")
RACE_HOLD_S = 0.075


HTML = """<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>渡口剧场 · 票务台</title>
<style>
:root{font:16px/1.5 system-ui;color:#203c39;background:#ebf2ec}
main{max-width:46rem;margin:5vh auto;padding:clamp(16px,5vw,38px);background:#fff;border-radius:14px}
h1{margin:.3rem 0}.grid{display:flex;flex-wrap:wrap;gap:18px}dt,small{color:#536962}dd{margin:0;font-weight:600}
nav{display:flex;gap:8px;flex-wrap:wrap}button{font:inherit;color:#fff;background:#126253;padding:8px 12px;
border:0;border-radius:6px}button:disabled{color:#62726b;background:#e0e7e0}output{font-weight:700}
</style><main><small>渡口剧场 · 隔离票务演练</small><h1>最后一张票</h1>
<p>演出票 T1，票价 36.00 模拟元。两位顾客同时提交，支付后可取消并观察退款确认。</p>
<p>柜台状态：<output id="status" aria-live="polite">载入中</output></p>
<dl class="grid"><div><dt>余票</dt><dd data-remaining></dd></div>
<div><dt>支付（分）</dt><dd data-paid-cents></dd></div>
<div><dt>退款回执（分）</dt><dd data-receipt-cents></dd></div>
<div><dt>投递检查点</dt><dd data-checkpoint></dd></div>
<div><dt>应用版本</dt><dd data-build></dd></div></dl>
<nav aria-label="票务操作">
<button data-action="race" disabled>并发购票</button><button data-action="pay" disabled>支付票款</button>
<button data-action="cancel" disabled>取消并观察回执丢失</button><button data-action="retry" disabled>重投退款事件</button>
</nav><p id="notice" role="status"></p><ol id="responses" aria-label="购票请求响应"></ol></main>
<script>
const $=s=>document.querySelector(s), buttons=[...document.querySelectorAll('button')];
let seq=0, busy=false;
const nextAction={open:'race',sold:'pay',paid:'cancel',retry_pending:'retry'};
async function desk() {
 const r=await fetch('/desk',{cache:'no-store'});if (!r.ok) throw Error('柜台状态不可用');return r.json()
}
function show(s) {
 $('#status').textContent=s.state;
 for(const [selector,key] of [['[data-remaining]','remaining'],['[data-paid-cents]','paid_cents'],
   ['[data-receipt-cents]','receipt_cents'],['[data-checkpoint]','checkpoint'],['[data-build]','build']])
  $(selector).textContent=String(s[key]);
 for(const b of buttons)b.disabled=busy || nextAction[s.checkpoint]!==b.dataset.action;
 $('#status').dataset.seq=String(++seq);
}
async function post(path, body) {
 const r=await fetch(path,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
 return {http:r.status,...await r.json()}
}
async function waitFor(checkpoint) {
 const until=performance.now()+6000;
 do { const s=await desk();if(s.checkpoint===checkpoint || s.checkpoint==='worker_error')return s;
  await new Promise(r=>setTimeout(r,18)) } while(performance.now()<until);
 throw Error('队列未到检查点；未观察到完成')
}
async function act(action) {
 if(busy)return;busy=true;buttons.forEach(b=>b.disabled=true);
 const notice=$('#notice');notice.textContent='处理中';
 try {
  if(action==='race') {
   const results=await Promise.all(['buy-A','buy-B'].map(request_id=>post('/tickets',{request_id})));
   const list=$('#responses');list.replaceChildren();
   for(const r of results){const li=document.createElement('li');li.textContent=r.request_id+' · '+r.http+' · '+r.result;list.appendChild(li)}
   notice.textContent='收到两份购票响应'
  } else {
   const r=await post('/'+action,{});if(r.http>=400)throw Error('操作未受理：'+r.result);
   notice.textContent=r.result==='enqueued'?'已提交退款，正在观察回执':r.result==='redelivered'?'已重投同一事件':'收到付款确认'
  }
  const wanted={race:'sold',pay:'paid',cancel:'retry_pending',retry:'settled'}[action];
  const state=await waitFor(wanted);
  busy=false;show(state);notice.textContent=state.checkpoint===wanted?'已取得本步检查点':'未能确认投递终态'
 } catch(error){busy=false;notice.textContent=String(error);try{show(await desk())}catch(_){notice.textContent='柜台状态未知'}}
}
buttons.forEach(b=>b.addEventListener('click',()=>act(b.dataset.action)));
desk().then(show).catch(()=>{$('#notice').textContent='无法读取票务台，当前状态未知'});
</script></html>"""


def _ledger_path(path):
    return Path(path).with_name("refund-ledger.sqlite3")


@contextmanager
def _db(path, *, write=False):
    # mode=ro will fail (rather than silently create an empty evidence source).
    uri = Path(path).resolve().as_uri() + ("?mode=rw" if write else "?mode=ro")
    with closing(sqlite3.connect(uri, uri=True, timeout=3, isolation_level=None)) as conn:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        try:
            yield conn
        except BaseException:
            conn.rollback()
            raise
        else:
            conn.commit()


def _init(path, corrected):
    with closing(sqlite3.connect(path)) as db:
        db.executescript("""
            PRAGMA journal_mode=WAL;
            CREATE TABLE seat(id INTEGER PRIMARY KEY CHECK(id=1),remaining INTEGER NOT NULL CHECK(remaining IN(0,1)));
            INSERT INTO seat VALUES (1,1);
            CREATE TABLE ticket(id TEXT PRIMARY KEY,buyer TEXT UNIQUE NOT NULL,status TEXT NOT NULL);
            CREATE TABLE payment(ticket_id TEXT PRIMARY KEY REFERENCES ticket(id),amount_cents INTEGER NOT NULL);
            CREATE TABLE outbox(event_id TEXT PRIMARY KEY,ticket_id TEXT UNIQUE NOT NULL REFERENCES ticket(id),
                                amount_cents INTEGER NOT NULL,status TEXT NOT NULL);
            CREATE TABLE delivery(attempt INTEGER PRIMARY KEY,event_id TEXT NOT NULL REFERENCES outbox(event_id),
                                  outcome TEXT NOT NULL,amount_cents INTEGER NOT NULL);
            CREATE TABLE receipt(event_id TEXT PRIMARY KEY REFERENCES outbox(event_id),amount_cents INTEGER NOT NULL);
            CREATE TABLE purchase_request(request_id TEXT PRIMARY KEY,start_us INTEGER NOT NULL,end_us INTEGER NOT NULL,
                                          http INTEGER NOT NULL,result TEXT NOT NULL,ticket_id TEXT NOT NULL);
        """)
    with closing(sqlite3.connect(_ledger_path(path))) as ledger:
        ledger.executescript("""
            PRAGMA journal_mode=WAL;
            CREATE TABLE refund_entry(entry_id INTEGER PRIMARY KEY,event_id TEXT NOT NULL,amount_cents INTEGER NOT NULL);
        """)
        if corrected:
            ledger.execute("CREATE UNIQUE INDEX one_credit_per_event ON refund_entry(event_id)")


_STATES = {"open": "待购票", "sold": "待支付", "paid": "已支付", "queued": "退款已入队",
           "delivering": "正在投递退款", "retry_pending": "退款待回执", "retry_queued": "重投已入队",
           "settled": "已确认退款", "worker_error": "投递异常"}


def _projection(db):
    """Public receipt view: does not consult payment-service refund entries."""
    event = db.execute("SELECT event_id,status FROM outbox").fetchone()
    count = db.execute("SELECT count(*) FROM ticket").fetchone()[0]
    paid = db.execute("SELECT coalesce(sum(amount_cents),0) FROM payment").fetchone()[0]
    checkpoint = event["status"] if event else ("paid" if paid else "sold" if count else "open")
    return {"state": _STATES[checkpoint], "checkpoint": checkpoint, "tickets": count,
            "remaining": db.execute("SELECT remaining FROM seat WHERE id=1").fetchone()[0],
            "paid_cents": paid, "event_id": event["event_id"] if event else "",
            "receipt_cents": db.execute("SELECT coalesce(sum(amount_cents),0) FROM receipt").fetchone()[0]}


def snapshot(path):
    """Read stored facts directly, not the implementation of the public view.

    These are two read-only, database-local transactions, not a distributed
    atomic snapshot. Only compare them after observing a named stable checkpoint.
    """
    with _db(path) as db:
        # Derive the pre-refund phase from the actual ticket status. The HTTP
        # receipt projection, in contrast, derives it from the paid amount.
        ticket = db.execute("SELECT status FROM ticket WHERE id=?", (TICKET,)).fetchone()
        outbox = db.execute("SELECT event_id,status FROM outbox WHERE ticket_id=?", (TICKET,)).fetchone()
        phase = outbox["status"] if outbox else (ticket["status"] if ticket else "open")
        stock = db.execute("""
            SELECT remaining, (SELECT count(*) FROM ticket) AS tickets,
                   (SELECT coalesce(sum(amount_cents),0) FROM payment) AS paid_cents,
                   (SELECT coalesce(sum(amount_cents),0) FROM receipt) AS receipt_cents,
                   (SELECT count(*) FROM delivery) AS deliveries
            FROM seat WHERE id=1
        """).fetchone()
        if stock is None:
            raise sqlite3.DatabaseError("missing inventory record")
        result = dict(stock)
        result.update(checkpoint=phase, state=_STATES.get(phase, "未识别状态"),
                      event_id=outbox["event_id"] if outbox else "")
    with _db(_ledger_path(path)) as ledger:
        count, amount = ledger.execute("SELECT count(*),coalesce(sum(amount_cents),0) FROM refund_entry").fetchone()
    result.update(refund_count=count, refund_cents=amount)
    return result


def evidence(path):
    """Durable receipts from each source. Preserve associations, not sorted codes."""
    with _db(path) as db:
        requests = [dict(r) for r in db.execute(
            "SELECT request_id,start_us,end_us,http,result,ticket_id FROM purchase_request ORDER BY request_id")]
        deliveries = [dict(r) for r in db.execute(
            "SELECT attempt,event_id,outcome,amount_cents FROM delivery ORDER BY attempt")]
    with _db(_ledger_path(path)) as ledger:
        entries = [dict(r) for r in ledger.execute(
            "SELECT entry_id,event_id,amount_cents FROM refund_entry ORDER BY entry_id")]
    return {"requests": requests, "deliveries": deliveries, "refund_entries": entries}


def _deliver(app, event_id):
    # Distinct transactions are intentional: the ledger may commit before the
    # receipt exists. No external I/O, money or identity is involved.
    with _db(app.path, write=True) as db:
        item = db.execute("SELECT amount_cents,status FROM outbox WHERE event_id=?", (event_id,)).fetchone()
        if not item or item["status"] not in ("queued", "retry_queued"):
            return
        amount = item["amount_cents"]
        attempt = 1 if item["status"] == "queued" else 2
        db.execute("UPDATE outbox SET status='delivering' WHERE event_id=?", (event_id,))
        db.execute("INSERT INTO delivery VALUES(?,?,'in_flight',?)", (attempt, event_id, amount))
    with _db(_ledger_path(app.path), write=True) as ledger:
        statement = "INSERT INTO refund_entry(event_id,amount_cents) VALUES(?,?)"
        if app.corrected:
            statement += " ON CONFLICT(event_id) DO NOTHING"
        ledger.execute(statement, (event_id, amount))
    lost = attempt == 1
    with _db(app.path, write=True) as db:
        db.execute("UPDATE delivery SET outcome=? WHERE attempt=? AND event_id=?",
                   ("lost_ack" if lost else "acknowledged", attempt, event_id))
        if not lost:
            db.execute("INSERT INTO receipt VALUES(?,?)", (event_id, amount))
        db.execute("UPDATE outbox SET status=? WHERE event_id=?", ("retry_pending" if lost else "settled", event_id))


def _worker(app):
    while True:
        event_id = app.jobs.get()
        try:
            if event_id is None:
                return
            # Test hook to observe pending work deterministically, never exposed to HTTP.
            if app.delivery_gate is not None and not app.delivery_gate.wait(timeout=5):
                raise RuntimeError("isolated worker did not reach checkpoint")
            _deliver(app, event_id)
        except (RuntimeError, sqlite3.Error):
            # Never manufacture an acknowledged result for an incomplete delivery.
            with _db(app.path, write=True) as db:
                db.execute("UPDATE outbox SET status='worker_error' WHERE event_id=?", (event_id,))
        finally:
            app.jobs.task_done()


class _Desk(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def setup(self):
        super().setup()
        self.connection.settimeout(5)

    def send(self, code, result):
        html = isinstance(result, str)
        data = (result if html else json.dumps(dict(result, build=self.server.build),
                                                ensure_ascii=False)).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ("text/html" if html else "application/json")+"; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path == "/":
            return self.send(200, HTML)
        if self.path == "/desk":
            with _db(self.server.path) as db:
                state = _projection(db)
            return self.send(200, state)
        return self.send(404, {"result": "unknown"})

    def do_POST(self):
        # Do not permit arbitrary actions/actors, amounts, callback URLs or SQL.
        if self.path not in ("/tickets", "/pay", "/cancel", "/retry"):
            return self.send(404, {"result": "unknown"})
        if self.headers.get("Origin") not in (None, f"http://127.0.0.1:{self.server.server_port}"):
            return self.send(403, {"result": "not_local_desk"})
        if self.headers.get_content_type() != "application/json":
            return self.send(415, {"result": "expected_json"})
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 1 <= length <= 256:
                raise ValueError
            body = json.loads(self.rfile.read(length))
        except (ValueError, UnicodeError):
            return self.send(400, {"result": "invalid_form"})
        if not isinstance(body, dict):
            return self.send(400, {"result": "invalid_form"})
        if self.path == "/tickets":
            if set(body) != {"request_id"} or body["request_id"] not in BUY_IDS:
                return self.send(422, {"result": "unknown_ticket_request"})
            return self.purchase(body["request_id"])
        if body:
            return self.send(422, {"result": "unexpected_fields"})
        code, result = self.advance()
        return self.send(code, result)

    def purchase(self, request_id):
        app = self.server
        start = app.now_us()
        with app.arrivals_lock:
            if request_id in app.arrivals:
                return self.send(409, {"request_id": request_id, "result": "request_already_admitted", "ticket_id": ""})
            app.arrivals.add(request_id)
        try:
            app.rendezvous.wait()
        except BrokenBarrierError:
            # No second simultaneous participant: this did not exercise the race.
            return self.send(503, {"request_id": request_id, "result": "pair_incomplete", "ticket_id": ""})
        sleep(RACE_HOLD_S)
        with _db(app.path, write=True) as db:
            accepted = db.execute("UPDATE seat SET remaining=0 WHERE id=1 AND remaining=1").rowcount == 1
            code, result, tid = (201, "accepted", TICKET) if accepted else (409, "sold_out", "")
            if accepted:
                db.execute("INSERT INTO ticket VALUES(?,?,'sold')", (tid, request_id))
            db.execute("INSERT INTO purchase_request VALUES(?,?,?,?,?,?)",
                       (request_id, start, app.now_us(), code, result, tid))
        return self.send(code, {"request_id": request_id, "result": result, "ticket_id": tid})

    def advance(self):
        app = self.server
        issue = None
        with _db(app.path, write=True) as db:
            state = _projection(db)["checkpoint"]
            if self.path == "/pay" and state == "sold":
                # Never restore the seat on cancellation before both members
                # of the one-shot purchase wave have durably closed.
                if db.execute("SELECT count(*) FROM purchase_request").fetchone()[0] != len(BUY_IDS):
                    return 409, {"result": "pair_incomplete", "checkpoint": state}
                db.execute("INSERT INTO payment VALUES(?,?)", (TICKET, PRICE_CENTS))
                db.execute("UPDATE ticket SET status='paid' WHERE id=?", (TICKET,))
                return 200, {"result": "paid", "ticket_id": TICKET, "paid_cents": PRICE_CENTS}
            if self.path == "/cancel" and state == "paid":
                paid = db.execute("SELECT amount_cents FROM payment WHERE ticket_id=?", (TICKET,)).fetchone()[0]
                db.execute("UPDATE ticket SET status='cancelled' WHERE id=?", (TICKET,))
                db.execute("UPDATE seat SET remaining=1 WHERE id=1")
                db.execute("INSERT INTO outbox VALUES(?,?,?,'queued')", (REFUND, TICKET, paid))
                issue = {"result": "enqueued", "event_id": REFUND, "amount_cents": paid}
            elif self.path == "/retry" and state == "retry_pending":
                event, amount = db.execute("SELECT event_id,amount_cents FROM outbox").fetchone()
                db.execute("UPDATE outbox SET status='retry_queued' WHERE event_id=?", (event,))
                issue = {"result": "redelivered", "event_id": event, "amount_cents": amount}
            else:
                return 409, {"result": "wrong_checkpoint", "checkpoint": state}
        # Commit before dispatch: an HTTP 202 only acknowledges enqueueing.
        app.jobs.put(issue["event_id"])
        return 202, issue


class _Server(ThreadingHTTPServer):
    daemon_threads = False  # join request handlers before deleting their DBs


@contextmanager
def tickets(corrected=False, *, delivery_gate: Event | None = None):
    """Run one local scenario with one seat, one fixed-price ticket and two stores."""
    if type(corrected) is not bool:
        raise ValueError("corrected must select one registered synthetic build")
    with TemporaryDirectory(prefix="ticket-desk-") as folder:
        path = Path(folder) / "desk.sqlite3"
        _init(path, corrected)
        with _Server(("127.0.0.1", 0), _Desk) as app:
            app.path, app.corrected, app.build = path, corrected, "corrected" if corrected else "observed"
            app.jobs, app.delivery_gate = Queue(), delivery_gate
            epoch = monotonic_ns()
            app.now_us = lambda: (monotonic_ns() - epoch) // 1000
            app.arrivals, app.arrivals_lock, app.rendezvous = set(), Lock(), Barrier(2, timeout=3)
            consumer = Thread(target=_worker, args=(app,), name="ticket-refund-worker")
            server = Thread(target=app.serve_forever, args=(0.03,), name="ticket-desk")
            consumer.start()
            server.start()
            try:
                yield app
            finally:
                app.shutdown()
                server.join()
                app.rendezvous.abort()
                if delivery_gate is not None:
                    delivery_gate.set()
                app.server_close()  # no handler can enqueue after the sentinel
                app.jobs.put(None)
                consumer.join()
