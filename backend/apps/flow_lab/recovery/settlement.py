"""A local, disposable last-ticket sale with a durable outbox and a refund consumer."""
from contextlib import closing, contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from threading import Barrier, Thread
from time import monotonic_ns

SCHEMA = """
CREATE TABLE sale(stock INTEGER, state TEXT, buyer TEXT, paid INTEGER, receipt INTEGER);
INSERT INTO sale VALUES (1, '可购', '', 0, 0);
CREATE TABLE outbox(event TEXT PRIMARY KEY, attempts INTEGER DEFAULT 0, ack INTEGER DEFAULT 0);
CREATE TABLE refunds(event TEXT, amount INTEGER);
CREATE TABLE processed(event TEXT PRIMARY KEY);
CREATE TABLE journal(event TEXT, outcome TEXT);
"""


def snapshot(path):
    with closing(sqlite3.connect(path)) as db:
        row = db.execute("""
            SELECT state, stock, buyer, paid, receipt, count(amount), coalesce(sum(amount),0),
                   coalesce((SELECT attempts FROM outbox),0), (SELECT count(*) FROM outbox WHERE ack=0),
                   coalesce(group_concat(event), '')
            FROM sale LEFT JOIN refunds ON 1=1
        """).fetchone()
    return dict(zip(("state","stock","买家","paid","回执分","refunds","refunded","投递次数","待确认","流水事件"), row),
                net=row[3]-row[6])


def log_entry(path):
    with closing(sqlite3.connect(path)) as db:
        row = db.execute("SELECT rowid,event,outcome FROM journal ORDER BY rowid DESC LIMIT 1").fetchone()
    return dict(zip(("序号","event","结果"), row))


def log(db, event, outcome):
    db.execute("INSERT INTO journal VALUES (?,?)", (event,outcome))
    return {"event":event,"result":outcome}


def consume(path, event, corrected):
    # The receipt is a customer-facing projection. The accounting journal is append-only.
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        if corrected and not db.execute("INSERT OR IGNORE INTO processed VALUES (?)", (event,)).rowcount:
            return "去重"
        db.execute("INSERT INTO refunds SELECT ?,paid FROM sale", (event,))
        db.execute("UPDATE sale SET state='已退', stock=1, receipt=paid")
        return "入账"


def dispatch(server, mode):
    with closing(sqlite3.connect(server.path)) as db, db:
        row = db.execute("SELECT event FROM outbox WHERE ack=0").fetchone()
        if not row:
            return 200, log(db,"空队列","无投递")
        event, = row
        db.execute("UPDATE outbox SET attempts=attempts+1 WHERE event=?", (event,))
        if mode == "offline":
            return 503, log(db,event,"消费端离线")
    # Each delivery uses a fresh consumer thread. Join at the observation boundary
    # so recovery depends only on durable state, never a sleep or cached result.
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=1) as executor:
        outcome = executor.submit(consume, server.path, event, server.corrected).result(timeout=6)
    with closing(sqlite3.connect(server.path)) as db, db:
        if mode == "drop":
            # Deliberately lose the ACK after the consumer's transaction committed.
            return 504, log(db,event,outcome+"未确认")
        db.execute("UPDATE outbox SET ack=1 WHERE event=?", (event,))
        return 200, log(db,event,outcome+"已确认")


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def send_body(self, status, content, kind):
        self.send_response(status)
        self.send_header("Content-Type", kind+"; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(content)))
        self.end_headers()
        self.wfile.write(content)

    def do_GET(self):
        if self.path != "/":
            return self.send_error(404)
        sale = snapshot(self.server.path)
        body = f"""<!doctype html><meta charset=utf-8><h1>票务中心</h1>
            订单状态 <output>{sale['state']}</output>
            累计退款 <strong>{sale['回执分']}</strong> 分"""
        self.send_body(200,body.encode(),"text/html")

    def do_POST(self):
        start = self.server.clock()
        if self.path in ("/buy/A","/buy/B"):
            self.server.gate.wait(timeout=6)
            with closing(sqlite3.connect(self.server.path)) as db, db:
                accepted = db.execute("UPDATE sale SET stock=stock-1, state='待出票', buyer=?, paid=4200 "
                                      "WHERE stock>0", (self.path[-1],)).rowcount
            http = 202 if accepted else 409
            result = {"event":"抢票", "result":"已受理" if accepted else "已售罄"}
        elif self.path == "/issue":
            # Issuance fails. Persist the follow-up in the same transaction as the state change.
            with closing(sqlite3.connect(self.server.path)) as db, db:
                if not db.execute("UPDATE sale SET state='待补偿' WHERE state='待出票'").rowcount:
                    return self.send_error(409)
                db.execute("INSERT INTO outbox(event) VALUES ('refund-T1')")
                http, result = 503, log(db,"refund-T1","出票失败，补偿入队")
        elif self.path in ("/tick/drop","/tick/online","/tick/offline"):
            http, result = dispatch(self.server, self.path.split("/")[-1])
        else:
            return self.send_error(404)
        sale = snapshot(self.server.path)
        payload = {**result, "build":"corrected" if self.server.corrected else "observed", "state":sale["state"], "回执分":sale["回执分"],
                   "start_us":start, "end_us":self.server.clock()}
        self.send_body(http,json.dumps(payload).encode(),"application/json")


@contextmanager
def ticket_office(corrected):
    with TemporaryDirectory() as tmp, ThreadingHTTPServer(("127.0.0.1",0), Handler) as server:
        server.path = Path(tmp)/"tickets.sqlite"
        server.gate = Barrier(2)
        server.corrected = corrected
        with closing(sqlite3.connect(server.path)) as db:
            db.executescript(SCHEMA)
        start = monotonic_ns()
        server.clock = lambda: (monotonic_ns()-start)//1000
        thread = Thread(target=server.serve_forever, args=(0.05,), daemon=True)
        thread.start()
        try:
            yield server
        finally:
            server.shutdown()
            thread.join()
