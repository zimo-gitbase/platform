"""Exercise the real local ticket desk; no live product, model, or account needed."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from http.client import HTTPConnection
import json
import sqlite3
from threading import Event
from time import monotonic, sleep
from unittest import TestCase

from apps.flow_lab.crossmodule import fixture


def request(app, path, body=None):
    conn = HTTPConnection("127.0.0.1", app.server_port, timeout=6)
    try:
        if body is None:
            conn.request("GET", path)
        else:
            conn.request("POST", path, json.dumps(body), {"Content-Type": "application/json"})
        res = conn.getresponse()
        raw = res.read()
        return res.status, (json.loads(raw) if res.getheader("Content-Type").startswith("application/json")
                            else raw.decode("utf-8"))
    finally:
        conn.close()


def race(app):
    # Deliberately submit actual separate connections, not a single batch operation.
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(request, app, "/tickets", {"request_id": key}) for key in ("buy-A", "buy-B")]
        return [f.result(timeout=6) for f in futures]


def until(app, checkpoint):
    limit = monotonic() + 3
    while True:
        status, row = request(app, "/desk")
        if status != 200 or row["checkpoint"] == "worker_error":
            raise AssertionError(f"incomplete observation: {status} {row}")
        if row["checkpoint"] == checkpoint:
            return row
        if monotonic() >= limit:
            raise AssertionError(f"did not observe {checkpoint}; last read {row}")
        sleep(.01)


class TicketFixtureTest(TestCase):
    def test_pair_has_server_measured_overlap_and_linked_results(self):
        with fixture.tickets() as app:
            self.assertEqual(app.server_address[0], "127.0.0.1")
            self.assertTrue(app.path.is_file())
            status, html = request(app, "/")
            self.assertEqual(status, 200)
            self.assertIn("并发购票", html)
            self.assertEqual(request(app, "/desk")[1]["build"], "observed")
            responses = race(app)
            paired = {r["request_id"]: (status, r["result"], r["ticket_id"]) for status, r in responses}
            self.assertEqual(set(paired), {"buy-A", "buy-B"})
            self.assertEqual(set(paired.values()), {(201, "accepted", "T1"), (409, "sold_out", "")})
            rows = fixture.evidence(app.path)["requests"]
            self.assertEqual(len(rows), 2)
            for row in rows:
                self.assertEqual(paired[row["request_id"]], (row["http"], row["result"], row["ticket_id"]))
            overlap = min(r["end_us"] for r in rows) - max(r["start_us"] for r in rows)
            self.assertGreater(overlap, 0)
            stored = fixture.snapshot(app.path)
            self.assertEqual((stored["tickets"], stored["remaining"], stored["checkpoint"]), (1, 0, "sold"))
            # Reusing an already admitted fixture request cannot consume additional inventory.
            self.assertEqual(request(app, "/tickets", {"request_id": "buy-A"})[1]["result"],
                             "request_already_admitted")
        self.assertFalse(app.path.exists())

    def test_storage_reader_does_not_reuse_the_http_view_or_create_absent_evidence(self):
        with fixture.tickets() as app:
            race(app)
            # Fault injection in the disposable test data only: a ticket marked
            # paid with no actual payment. The desk and persistent read must no
            # longer agree on the phase; a copy of /desk would conceal this.
            with closing(sqlite3.connect(app.path)) as writer:
                writer.execute("UPDATE ticket SET status='paid' WHERE id='T1'")
                writer.commit()
            self.assertEqual(request(app, "/desk")[1]["checkpoint"], "sold")
            stored = fixture.snapshot(app.path)
            self.assertEqual((stored["checkpoint"], stored["paid_cents"]), ("paid", 0))
            missing = app.path.with_name("absent.sqlite3")
            with self.assertRaises(sqlite3.OperationalError):
                fixture.snapshot(missing)
            self.assertFalse(missing.exists())

    def test_dispatch_ack_does_not_prove_credit_or_final_ack(self):
        # The gate is a test-only hook, never an HTTP parameter. Hold the worker
        # to distinguish observation ending early from an observed zero amount.
        gate = Event()
        with fixture.tickets(delivery_gate=gate) as app:
            self.assertEqual(request(app, "/pay", {})[0], 409)
            self.assertEqual(request(app, "/retry", {})[0], 409)
            self.assertEqual(request(app, "/tickets", {"request_id": "unregistered"})[0], 422)
            race(app)
            self.assertEqual(request(app, "/pay", {})[1]["paid_cents"], 3600)
            self.assertEqual(request(app, "/pay", {})[0], 409)
            reply, body = request(app, "/cancel", {})
            self.assertEqual((reply, body["result"], body["event_id"]), (202, "enqueued", "refund-T1"))
            data = fixture.snapshot(app.path)
            self.assertEqual((data["checkpoint"], data["remaining"], data["refund_count"], data["receipt_cents"]),
                             ("queued", 1, 0, 0))
            self.assertEqual(request(app, "/retry", {})[0], 409)
            self.assertEqual(fixture.evidence(app.path)["deliveries"], [])
            gate.set()
            public = until(app, "retry_pending")
            self.assertNotIn("refund_cents", public)
            self.assertEqual(public["receipt_cents"], 0)
            self.assertEqual(fixture.snapshot(app.path)["refund_cents"], 3600)
            self.assertEqual(fixture.evidence(app.path)["deliveries"][0]["outcome"], "lost_ack")

    def test_redelivery_same_event_original_and_corrected_builds(self):
        # Independent synthetic business rule: a cancellation can credit only
        # the paid amount once. Do not substitute an HTTP status for that rule.
        for corrected, entries in [(False, 2), (True, 1)]:
            with self.subTest(corrected=corrected), fixture.tickets(corrected) as app:
                race(app)
                self.assertEqual(request(app, "/pay", {})[0], 200)
                self.assertEqual(request(app, "/cancel", {})[0], 202)
                until(app, "retry_pending")
                self.assertEqual(request(app, "/cancel", {})[0], 409)
                self.assertEqual(request(app, "/retry", {})[1]["event_id"], "refund-T1")
                public = until(app, "settled")
                self.assertEqual(public["build"], "corrected" if corrected else "observed")
                self.assertEqual((public["paid_cents"], public["receipt_cents"]), (3600, 3600))
                self.assertEqual(request(app, "/retry", {})[0], 409)
                db = fixture.snapshot(app.path)
                self.assertEqual((db["event_id"], db["remaining"], db["tickets"]), ("refund-T1", 1, 1))
                self.assertEqual((db["refund_count"], db["refund_cents"]), (entries, entries*3600))
                audit = fixture.evidence(app.path)
                self.assertEqual([(r["attempt"], r["event_id"], r["outcome"]) for r in audit["deliveries"]],
                                 [(1, "refund-T1", "lost_ack"), (2, "refund-T1", "acknowledged")])
                self.assertEqual([(r["entry_id"], r["event_id"], r["amount_cents"]) for r in audit["refund_entries"]],
                                 [(n, "refund-T1", 3600) for n in range(1, entries+1)])
