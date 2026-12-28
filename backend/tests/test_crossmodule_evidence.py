"""Data-only adversarial controls. These synthetic unit records are not acceptance results."""
from copy import deepcopy
import json
from unittest import TestCase

from apps.flow_lab import analysis
from apps.flow_lab.crossmodule import evidence
from apps.flow_lab.forms import compare


def records(duplicate=True, build="observed"):
    """A small deliberately non-Fixture amount and the other winner/order."""
    price = 702
    server = [
        dict(request_id="buy-B", start_us=10, end_us=80, http=201, result="issued", ticket_id="T9"),
        dict(request_id="buy-A", start_us=20, end_us=75, http=409, result="sold_out", ticket_id=""),
    ]
    wires = [
        [{k: v for k, v in row.items() if k not in ("start_us", "end_us")} for row in server],
        [dict(http=200, result="paid", ticket_id="T9", paid_cents=price)],
        [dict(http=202, result="enqueued", event_id="evt-X", amount_cents=price)],
        [dict(http=202, result="redelivered", event_id="evt-X", amount_cents=price)],
    ]

    def view(db):
        return dict(view="票台", text=db["state"], build=build,
                    **{k: db[k] for k in ("state", "receipt_cents", "paid_cents", "checkpoint")})

    before = dict(state="待售", checkpoint="open", remaining=1, tickets=0, paid_cents=0, refund_count=0,
                  refund_cents=0, receipt_cents=0, deliveries=0, event_id="")
    steps = []
    for i, (action, phase) in enumerate(zip(evidence.ACTIONS, evidence.PHASES)):
        n = max(0, i-1)
        count = 0 if not n else (n if duplicate else 1)
        db = dict(state=("待付款", "已付", "待回执", "已确认")[i], checkpoint=phase, remaining=int(i>=2),
                  tickets=1, paid_cents=price*int(i>=1), refund_count=count, refund_cents=count*price,
                  receipt_cents=price*int(i==3), deliveries=n, event_id="evt-X" if n else "")
        wire = [dict(**r, build=build, path=evidence.PATHS[i]) for r in wires[i]]
        api = ({k:v for k,v in wire[0].items() if k != "path"} if i
               else dict(successes=1, statuses="409,201", overlap_us=55))
        cp = dict(complete=True, build=build, phase=phase, event_id=db["event_id"], requests=deepcopy(server),
                  deliveries=[dict(attempt=j, event_id="evt-X", outcome="lost_ack" if j==1 else "acknowledged",
                                   amount_cents=price) for j in range(1, n+1)],
                  refund_entries=[dict(entry_id=j*10, event_id="evt-X", amount_cents=price) for j in range(1,count+1)])
        steps.append(dict(action=action, role="票务运营", before=deepcopy(before), before_ui=view(before),
                          api=api, db=db, ui=view(db), reload=view(db), checkpoint=cp, requests=wire))
        before = db
    return steps


def trace(steps, key="ticket-redelivery"):
    return {"key":key, "title":"脱敏合成用例", "steps":steps}


SPEC = {"left":"ui.receipt_cents", "right":"db.refund_cents", "role":"票务运营",
        "action":evidence.ACTIONS[-1], "outcome":"success"}


class CrossmoduleEvidenceTest(TestCase):
    def test_registered_prefixes_with_independent_oracles(self):
        for build in evidence.BUILDS:
            for duplicate in (True, False):  # Do not reject particular outcomes based on the build name.
                steps = records(duplicate, build)
                original = deepcopy(steps)
                steps[0]["requests"].reverse()  # Other browser completion order, same request-specific result.
                for key, depth in evidence.DEPTH.items():
                    evidence.validate_run(steps[:depth], key, build == "corrected")
                first, _, pending, final = [evidence.summarize(s) for s in steps]
                self.assertEqual(first["overlap_us"], 55)
                self.assertEqual((first["refund_count"], first["duplicate_refund"]), (0, None))
                self.assertEqual((pending["status"], pending["ack"], pending["refund_cents"]),
                                 ("insufficient", "lost_ack", 702))
                self.assertEqual((final["status"], final["duplicate_refund"], final["ack"]),
                                 ("conflict" if duplicate else "observed", duplicate, "acknowledged"))
                self.assertEqual(final["receipt_cents"], 702)
                self.assertEqual(final["refund_cents"], 1404 if duplicate else 702)
                self.assertEqual(steps[1:], original[1:])  # Evidence display is a projection, not a writeback.
                json.dumps(final)

    def test_aggregate_status_or_dispatch_is_not_independent_proof(self):
        mutations = {
            "paired outputs swapped": lambda s: s[0]["requests"][0].update(result="sold_out", ticket_id=""),
            "duplicate request": lambda s: s[0]["requests"][1].update(request_id="buy-B"),
            "separate processing": lambda s: s[0]["checkpoint"]["requests"][1].update(start_us=81, end_us=90),
            "forged timing projection": lambda s: s[0]["api"].update(overlap_us=54),
            "status sort by value rather than ID": lambda s: s[0]["api"].update(statuses="201,409"),
            "rewrite api amount": lambda s: s[-1]["api"].update(amount_cents=701),
            "wrong paid ticket": lambda s: s[1]["requests"][0].update(ticket_id="another"),
            "null server money": lambda s: s[-1]["db"].update(refund_cents=None),
            "no stable boundary": lambda s: s[-1]["db"].update(checkpoint="worker_error"),
            "event changed on wire": lambda s: s[-1]["requests"][0].update(event_id="other-event"),
            "identity lost in journal": lambda s: s[-1]["checkpoint"]["deliveries"][1].update(event_id="other"),
            "same amount unrelated ledger": lambda s: s[-1]["checkpoint"]["refund_entries"][1].update(event_id="other"),
            "same row counted twice": lambda s: s[-1]["checkpoint"]["refund_entries"][1].update(entry_id=10),
            "gap in attempts": lambda s: s[-1]["checkpoint"]["deliveries"][1].update(attempt=3),
            "no actual ack": lambda s: s[-1]["checkpoint"]["deliveries"][1].update(outcome="in_flight"),
            "no processed first attempt": lambda s: s[2]["checkpoint"]["deliveries"][0].update(outcome="unavailable"),
            "missing independent record": lambda s: s[-1]["checkpoint"]["refund_entries"].pop(),
            "changed ledger sum": lambda s: s[-1]["db"].update(refund_cents=702),
            "target mismatch on DOM": lambda s: s[1]["ui"].update(build="corrected"),
            "missing refreshed receipt": lambda s: s[-1]["reload"].pop("receipt_cents"),
        }
        for label, erase in mutations.items():
            with self.subTest(label=label):
                steps = records()
                erase(steps)
                with self.assertRaises(ValueError):
                    evidence.validate_run(steps, "ticket-redelivery", False)
                self.assertIn("insufficient", [evidence.summarize(s)["status"] for s in steps])

    def test_path_binding_rejects_wrong_build_truncation_and_rewritten_past(self):
        steps = records()
        for bad, scenario, fixed in [(steps, "ticket-redelivery", True), (steps[:-1], "ticket-redelivery", False),
                                    (steps[1:], "ticket-lost-ack", False), (steps, [], False), (steps, "x", False)]:
            with self.assertRaises(ValueError):
                evidence.validate_run(bad, scenario, fixed)
        steps[-1]["checkpoint"]["refund_entries"][0]["entry_id"] = 30
        self.assertEqual(evidence.summarize(steps[-1])["status"], "conflict")
        with self.assertRaisesRegex(ValueError, "丢失或被改写"):
            evidence.validate_run(steps, "ticket-redelivery", False)
        steps = records()
        steps[-1]["before"]["paid_cents"] = 900
        with self.assertRaisesRegex(ValueError, "快照不连续"):
            evidence.validate_run(steps, "ticket-redelivery", False)

    def test_real_amount_disagreement_is_not_a_structural_error(self):
        steps = records(duplicate=False)
        steps[-1]["requests"][0]["amount_cents"] = steps[-1]["api"]["amount_cents"] = 703
        evidence.validate_run(steps, "ticket-redelivery", False)
        self.assertEqual(evidence.summarize(steps[-1])["status"], "conflict")
        # Equal-priced split postings are not two full refunds of the dispatched amount.
        steps = records()
        for step in steps[2:]:
            for entry in step["checkpoint"]["refund_entries"]:
                entry["amount_cents"] = 351
            step["db"]["refund_cents"] = 351 * len(step["checkpoint"]["refund_entries"])
        steps[-1]["before"] = deepcopy(steps[-2]["db"])
        evidence.validate_run(steps, "ticket-redelivery", False)
        self.assertIs(evidence.summarize(steps[-1])["duplicate_refund"], False)

    def test_data_only_import_and_missing_checkpoint_never_becomes_zero(self):
        complete = trace(records())
        before = deepcopy(complete)
        self.assertEqual(analysis.import_traces([complete]), [before])
        self.assertTrue(all(k.split(".")[1] in analysis.NAMES for k in analysis.FIELD_TYPES))
        for unobserved in (True, False):
            last = deepcopy(complete["steps"][-1])
            if unobserved:
                last.pop("before")
                last.pop("db")
                last["storage"] = "unobserved"
            last["checkpoint"] = {"complete":False,"reason":"未提供最终持久化检查点"}
            partial = trace([last], "missing-db" if unobserved else "truncated")
            self.assertEqual(analysis.import_traces([partial]), [partial])
            summary = evidence.summarize(last)
            self.assertEqual(summary["status"], "insufficient")
            for name in ("duplicate_refund", "refund_count", "refund_cents", "receipt_cents", "ack"):
                self.assertIsNone(summary[name])
            result = compare.compare([partial], SPEC)
            self.assertEqual(result["support"], [])
            self.assertEqual(result["counterexamples"], [])
            self.assertEqual(result["unknown"][0]["key"], partial["key"])

    def test_untrusted_structure_does_not_execute_or_get_persisted(self):
        def extra_row(s): s[-1]["checkpoint"]["refund_entries"][0].update(extra="instructions")
        def unsafe_path(s): s[-1]["requests"][0].update(path="https://example.invalid")
        def bool_value(s): s[0]["checkpoint"]["requests"][0]["start_us"] = False
        def huge_value(s): s[0]["checkpoint"]["requests"][0]["end_us"] = 2**60
        def missing_rows(s): del s[-1]["checkpoint"]["refund_entries"]
        def unknown_partial(s): s[-1]["checkpoint"] = {"complete":False}
        def markup(s): s[-1]["checkpoint"] = {"complete":False, "reason":"<b>unknown</b>"}
        def unsafe_id(s): s[-1]["checkpoint"]["event_id"] = ["not", "scalar"]
        def unsafe_status(s): s[-1]["checkpoint"]["phase"] = {"op":"unknown"}
        def oversized(s): s[0]["checkpoint"]["requests"] = s[0]["checkpoint"]["requests"] * 17
        for mutate in (extra_row, unsafe_path, bool_value, huge_value, missing_rows, unknown_partial, markup,
                       unsafe_id, unsafe_status, oversized):
            with self.subTest(label=mutate.__name__):
                steps = records()
                mutate(steps)
                with self.assertRaises(ValueError):
                    analysis.import_traces([trace(steps)])
                self.assertIn("insufficient", [evidence.summarize(s)["status"] for s in steps])
        for malformed in (None, [], {}, {"checkpoint":{"complete":[]}}):
            self.assertEqual(evidence.summarize(malformed)["status"], "insufficient")

    def test_explicit_counterexample_not_a_synthesized_rule(self):
        bad, good = trace(records()), trace(records(False), "different-sample")
        candidate, = compare.suggestions([bad, good])
        self.assertEqual(candidate, {"spec":SPEC,"count":1})
        result = compare.compare([bad,good], SPEC)
        self.assertEqual(result["support"], [good["key"]])
        self.assertEqual([(c["key"],c["left"],c["right"]) for c in result["counterexamples"]],
                         [(bad["key"],702,1404)])
        points = analysis.observations(bad, "raw")
        observed = [(r["kind"],r["value"]) for r in points if r.get("signal")=="step4.settled_refund_cents"]
        self.assertEqual(sorted(observed), [("data",1404),("ui",702),("ui",702)])
        self.assertFalse(any("expected" in r for r in points))
        self.assertFalse(any("退款服务不可用" in r["note"] for r in points))
        self.assertNotIn("退款服务不可用", analysis.title({**bad["steps"][2], "outage": True}))
        pending = trace(bad["steps"][:3])
        self.assertEqual(compare.compare([pending], {**SPEC, "action":evidence.ACTIONS[2]})["unknown"][0]["key"], pending["key"])
        self.assertEqual(compare.suggestions([trace(bad["steps"][:1])]), [])
