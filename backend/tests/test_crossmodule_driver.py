"""Exercise the bounded local ticket explorer, including the real Chromium/HTTP/SQLite path."""
import importlib.util
import os
from pathlib import Path
import shutil
import sqlite3
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from apps.flow_lab import probe
from apps.flow_lab.crossmodule import driver, fixture
from apps.flow_lab.exploration.browser import NotReproducible


def has_browser():
    if not importlib.util.find_spec("playwright"):
        return False
    path = os.environ.get("CHROMIUM_PATH") or shutil.which("chromium")
    if path:
        return Path(path).is_file()
    # The standard Playwright-managed browser also works without a system executable.
    from playwright.sync_api import sync_playwright
    with sync_playwright() as pw:
        return Path(pw.chromium.executable_path).is_file()


class TicketDriverTest(unittest.TestCase):
    def test_only_registered_bounded_scenarios_before_any_navigation(self):
        with patch.object(probe, "chromium") as launch, patch.object(driver, "_session") as session:
            for bad in (0, 5, -1, None, "1", True, 1.0):
                with self.subTest(limit=bad), self.assertRaises(ValueError):
                    driver.explore(bad)
            for scenario, build in (("not-listed", False), ("http://example.invalid/", False),
                                    ([], False), ("ticket-overlap", 1)):
                with self.subTest(scenario=scenario, build=build), self.assertRaises(NotReproducible):
                    driver.replay(None, scenario, build)
            launch.assert_not_called()
            session.assert_not_called()

    def test_exact_origin_registered_route_and_verb(self):
        base = "http://127.0.0.1:8012"
        self.assertTrue(driver._allow(base + "/desk", "GET", 8012))
        self.assertTrue(driver._allow(base + "/tickets", "POST", 8012))
        for url, verb in ((base + "/tickets?x=1", "POST"), (base + "/other", "GET"),
                          (base + "/desk", "POST"), (base + "/pay", "DELETE"),
                          (base.replace("8012", "8013") + "/", "GET"),
                          ("http://localhost:8012/desk", "GET"), ("https://127.0.0.1:8012/desk", "GET")):
            with self.subTest(url=url, verb=verb):
                self.assertFalse(driver._allow(url, verb, 8012))

    def test_join_measured_server_intervals_to_the_correct_browser_response(self):
        a = dict(request_id="buy-A", http=409, result="sold_out", ticket_id="")
        b = dict(request_id="buy-B", http=201, result="accepted", ticket_id="T1")
        rows = [dict(a, start_us=12, end_us=66), dict(b, start_us=32, end_us=73)]
        self.assertEqual(driver._pair([b, a], rows), {"successes": 1, "statuses": "409,201", "overlap_us": 34})
        for changed in ([rows[0]], [rows[0], rows[0]],
                        [rows[0], {**rows[1], "start_us": 66}],
                        [{**rows[0], "http": 201}, {**rows[1], "http": 409}],
                        [rows[0], {**rows[1], "ticket_id": ""}],
                        [rows[0], {**rows[1], "end_us": True}]):
            with self.subTest(entries=changed), self.assertRaises(NotReproducible):
                driver._pair([b, a], changed)

    def test_missing_db_or_truncated_sources_never_become_empty_success(self):
        app = SimpleNamespace(path=None)
        with patch.object(fixture, "snapshot", side_effect=sqlite3.OperationalError("unavailable")):
            with self.assertRaisesRegex(NotReproducible, "未观测"):
                driver._storage(app, include_rows=True)
        with patch.object(fixture, "snapshot", return_value={"state": "?"}):
            with self.assertRaisesRegex(NotReproducible, "截断"):
                driver._storage(app)
        with patch.object(fixture, "snapshot", return_value={k: 0 for k in driver.DB_FIELDS}), \
                patch.object(fixture, "evidence", return_value={"requests": [], "deliveries": []}):
            with self.assertRaisesRegex(NotReproducible, "未完整"):
                driver._storage(app, include_rows=True)

    @unittest.skipUnless(has_browser(), "requires Playwright and a Chromium executable")
    def test_real_dispatch_ack_does_not_replace_missing_ledger(self):
        raw_evidence = fixture.evidence

        def missing_credits(path):
            rows = raw_evidence(path)
            rows["refund_entries"] = []
            return rows

        with probe.chromium() as browser, patch.object(fixture, "evidence", side_effect=missing_credits):
            with self.assertRaisesRegex(NotReproducible, "票务检查点无法相互印证"):
                driver.replay(browser, "ticket-lost-ack")

    @unittest.skipUnless(has_browser(), "requires Playwright and a Chromium executable")
    def test_live_explore_and_replay_compare_independent_effects(self):
        traces, meta = driver.explore(limit=2)
        self.assertEqual([t["key"] for t in traces], ["ticket-redelivery", "ticket-overlap"])
        self.assertEqual([meta["limit"], meta["scheduled"], meta["remaining"]], [2, 4, 2])
        self.assertEqual(len(traces[1]["steps"]), 1)
        self.assertEqual(traces[1]["steps"][0]["before"]["tickets"], 0)  # new fixture
        observed = traces[0]["steps"]
        with probe.chromium() as browser:
            corrected = driver.replay(browser, "ticket-redelivery", corrected=True)["steps"]
        for steps, build in ((observed, "observed"), (corrected, "corrected")):
            self.assertEqual([s["action"] for s in steps], list(driver.ACTIONS))
            self.assertEqual([s["checkpoint"]["phase"] for s in steps], ["sold", "paid", "retry_pending", "settled"])
            client = {r["request_id"]: (r["http"], r["result"], r["ticket_id"]) for r in steps[0]["requests"]}
            self.assertEqual(set(client.values()), {(201, "accepted", "T1"), (409, "sold_out", "")})
            server = steps[0]["checkpoint"]["requests"]
            self.assertEqual({r["request_id"]: (r["http"], r["result"], r["ticket_id"]) for r in server}, client)
            overlap = min(r["end_us"] for r in server) - max(r["start_us"] for r in server)
            self.assertEqual(steps[0]["api"]["overlap_us"], overlap)
            self.assertGreater(overlap, 0)
            for i, s in enumerate(steps):
                self.assertIs(s["checkpoint"]["complete"], True)
                self.assertEqual(s["action"], s["controls"][0])
                for raw in (s["before_ui"], s["ui"], s["reload"], *s["requests"], s["checkpoint"]):
                    self.assertEqual(raw["build"], build)
                if i:
                    self.assertEqual(steps[i-1]["db"], s["before"])
                    self.assertEqual(steps[i-1]["reload"], s["before_ui"])
            pending, settled = steps[-2:]
            self.assertEqual(pending["api"]["http"], 202)
            self.assertEqual(pending["reload"]["receipt_cents"], 0)
            self.assertEqual(pending["db"]["refund_cents"], 3600)  # committed before acknowledgement
            self.assertEqual(settled["api"]["event_id"], pending["api"]["event_id"])
            assert_event = settled["checkpoint"]["event_id"]
            self.assertEqual(assert_event, settled["api"]["event_id"])
            self.assertEqual([(r["attempt"], r["event_id"], r["outcome"]) for r in settled["checkpoint"]["deliveries"]],
                             [(1, assert_event, "lost_ack"), (2, assert_event, "acknowledged")])
            entries = settled["checkpoint"]["refund_entries"]
            self.assertTrue(all(e["event_id"] == assert_event for e in entries))
            self.assertEqual(len(entries), len({e["entry_id"] for e in entries}))
            self.assertEqual(sum(e["amount_cents"] for e in entries), settled["db"]["refund_cents"])
            self.assertEqual(settled["reload"]["receipt_cents"], 3600)
        # The UI receipt agrees; the independent service ledger distinguishes the two implementations.
        self.assertEqual([t[-1]["db"]["refund_count"] for t in (observed, corrected)], [2, 1])
        self.assertEqual([t[-1]["db"]["refund_cents"] for t in (observed, corrected)], [7200, 3600])
