"""Local synthetic SUT with one disposable reservation slot. Start in faulty or corrected mode, using a fresh SQLite store."""
import argparse
import json
import sqlite3
import tempfile
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


PAGE = """<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>合成场次预订</title>
<style>body{font:18px system-ui;max-width:680px;margin:60px auto;color:#20372b}
button{font:inherit;padding:9px 16px;margin:5px} output{display:block;margin:20px 0}</style>
<h1>场次余位</h1><p>选择一个场次，查看余位和预订状态。</p>
<button data-slot="full">上午场</button><button data-slot="available">下午场</button>
<output id="state" aria-live="polite"></output><button id="book" disabled>预订</button>
<script>
for (const button of document.querySelectorAll('[data-slot]')) button.onclick = async () => {
  const slot = button.dataset.slot;
  const [capacity, listing] = await Promise.all(['/capacity/', '/api/sessions/'].map(async prefix =>
    (await fetch(prefix + slot)).json()));
  const state = document.getElementById('state');
  state.textContent = capacity.remaining === 0 ? '已满' : '可预订';
  state.dataset.slot = slot;
  document.getElementById('book').disabled = capacity.remaining === 0;
};
</script></html>"""


def availability(remaining, fixed):
    if fixed:
        return "open" if remaining > 0 else "full"
    return "open" if remaining >= 0 else "full"


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, status, body, content_type="application/json"):
        data = body.encode() if isinstance(body, str) else json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        # Synthetic business roles only. There is no authentication in this fixture.
        if self.path == "/reserve/guest":
            return self.reply(403, {"code": "guest_read_only"})
        if self.path != "/reserve/member":
            return self.reply(404, {"code": "unknown_route"})
        with sqlite3.connect(self.server.store) as db:
            claimed = db.execute("UPDATE slots SET remaining = remaining - 1 "
                                 "WHERE slot = 'race' AND remaining > 0").rowcount
            if claimed:
                db.execute("INSERT INTO bookings(slot) VALUES ('race')")
        return self.reply(201 if claimed else 409, {"code": "booked" if claimed else "no_seats"})

    def do_GET(self):
        if self.path == "/":
            return self.reply(200, PAGE, "text/html; charset=utf-8")
        for prefix in ("/api/sessions/", "/capacity/"):
            if self.path.startswith(prefix):
                slot = self.path[len(prefix):]
                with sqlite3.connect(self.server.store) as db:
                    row = db.execute("SELECT remaining FROM slots WHERE slot = ?", (slot,)).fetchone()
                if row is None:
                    return self.reply(404, {"code": "unknown_session"})
                payload = ({"remaining": row[0]} if prefix == "/capacity/" else
                           {"availability": availability(row[0], self.server.fixed)})
                return self.reply(200, payload)
        self.reply(404, {"code": "unknown_route"})


@contextmanager
def fixture(port=0, fixed=False):
    with tempfile.TemporaryDirectory(prefix="seat-review-") as temp:
        store = Path(temp) / "seats.sqlite3"
        with sqlite3.connect(store) as db:
            db.execute("CREATE TABLE slots (slot TEXT PRIMARY KEY, remaining INTEGER NOT NULL)")
            db.execute("CREATE TABLE bookings (slot TEXT NOT NULL)")
            db.executemany("INSERT INTO slots VALUES (?, ?)", [("full", 0), ("available", 1), ("race", 1)])
        with ThreadingHTTPServer(("127.0.0.1", port), Handler) as server:
            server.store, server.fixed = store, fixed
            yield server


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fixed", action="store_true")
    parser.add_argument("--port", type=int, default=9421)
    args = parser.parse_args()
    with fixture(args.port, args.fixed) as app:
        print(f"http://127.0.0.1:{app.server_port}", flush=True)
        app.serve_forever()
