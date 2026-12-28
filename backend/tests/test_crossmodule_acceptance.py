"""Recalculate the checked-in Chromium capture offline; reject inconsistent/missing evidence.

These negatives edit copies, not the application or the committed capture. They are not new runs.
"""
from copy import deepcopy
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from unittest import TestCase

EXAMPLE = Path(__file__).resolve().parents[2] / "examples/crossmodule-consistency"
SPEC = spec_from_file_location("offline_ticket_acceptance", EXAMPLE / "verify.py")
verify = module_from_spec(SPEC)
SPEC.loader.exec_module(verify)


class IndependentTicketAcceptanceTests(TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.sample = verify.DEFAULT_SAMPLE
        cls.study = verify.read(cls.sample / "study.json")
        cls.capture = verify.read(cls.sample / "acceptance.json")
        cls.policy = verify.read(EXAMPLE / "decision.json")

    def test_actual_browser_archive_recomputes_with_no_app_or_database(self):
        audit = verify.verify(self.sample)
        self.assertGreater(audit["observed"]["overlap_us"], 0)
        self.assertGreater(audit["corrected"]["overlap_us"], 0)
        self.assertEqual([audit[b]["differences"] for b in ("observed", "corrected")], [2, 0])
        self.assertEqual([audit[b]["refund_cents"] for b in ("observed", "corrected")], [7200, 3600])

    def assertRejected(self, modify):
        archive = deepcopy(self.capture)
        first = archive["failure_run"]["details"][0]
        last = first["flow"]["steps"][-1]
        modify(archive, first["flow"], last)
        with self.assertRaises(verify.Rejected):
            verify.assess(self.study, archive, self.policy)

    def test_event_id_amount_and_reported_outcome(self):
        mutations = {
            "same amount, different refund event": lambda a, f, s: s["checkpoint"]["refund_entries"][1].update(event_id="refund-T2"),
            "ledger duplicate key": lambda a, f, s: s["checkpoint"]["refund_entries"][1].update(
                entry_id=s["checkpoint"]["refund_entries"][0]["entry_id"]),
            "queue HTTP receipt points at a different event": lambda a, f, s: s["requests"][0].update(event_id="refund-T2"),
            "lost acknowledgement omitted": lambda a, f, s: s["checkpoint"]["deliveries"].pop(0),
            "reported pass despite duplicate ledger": lambda a, f, s: f.update(differences=[]),
            "fees misreported in the evidence": lambda a, f, s: s["db"].update(refund_cents=3600),
        }
        for case, change in mutations.items():
            with self.subTest(case=case):
                self.assertRejected(change)

    def test_parallelism_uses_two_independently_paired_intervals_not_the_ui(self):
        def swap(a, f, s):
            left, right = f["steps"][0]["requests"]
            left["request_id"], right["request_id"] = right["request_id"], left["request_id"]

        def adjacent(a, f, s):
            rows = f["steps"][0]["checkpoint"]["requests"]
            first, second = sorted(rows, key=lambda r: r["start_us"])
            first["end_us"] = second["start_us"]  # touching intervals are not overlapping

        self.assertRejected(swap)
        self.assertRejected(adjacent)

    def test_missing_checks_are_not_silent_passes(self):
        for field in ("db", "ui", "reload", "checkpoint", "requests"):
            with self.subTest(field=field):
                self.assertRejected(lambda a, f, s: s.pop(field))
        self.assertRejected(lambda a, f, s: s.update(storage="unobserved"))
        self.assertRejected(lambda a, f, s: s["checkpoint"].update(complete=False, reason="window truncated"))
        self.assertRejected(lambda a, f, s: a["incomplete"][0]["consistency"].update(status="observed", refund_count=0))
        self.assertRejected(lambda a, f, s: a["after_import"].update(defects=2))

    def test_frozen_script_rule_or_build_cannot_be_swapped(self):
        def mutate_script(a, f, s):
            code = a["frozen"]["code_version"]
            code["content"] = code["content"].replace("assert not result['differences']", "assert True")

        self.assertRejected(mutate_script)
        self.assertRejected(lambda a, f, s: a["frozen"]["snapshot"]["cases"][0].update(code_version=99))
        self.assertRejected(lambda a, f, s: a["decision"]["decision"]["path_rules"][-1].update(expected=7200))
        self.assertRejected(lambda a, f, s: s["ui"].update(build="corrected"))
        self.assertRejected(lambda a, f, s: f.update(build="lab://corrected"))
        self.assertRejected(lambda a, f, s: a["corrected_run"].update(details=a["failure_run"]["details"]))

    def test_seed_or_rule_types_cannot_be_coerced(self):
        self.assertRejected(lambda a, f, s: f["steps"][0]["before"].update(remaining=True))
        self.assertRejected(lambda a, f, s: a["decision"]["decision"]["path_rules"][0].update(expected=False))

    def test_reordering_browser_callbacks_without_altering_the_pair_is_allowed(self):
        archive = deepcopy(self.capture)
        for name in ("failure_run", "corrected_run"):
            steps = archive[name]["details"][0]["flow"]["steps"]
            steps[0]["requests"].reverse()
            steps[1]["checkpoint"]["requests"].reverse()
            steps[-1]["checkpoint"]["deliveries"].reverse()
            steps[-1]["checkpoint"]["refund_entries"].reverse()
        verify.assess(self.study, archive, self.policy)

    def test_truncated_import_cannot_invent_zero_balance(self):
        partial = verify.read(self.sample / "partial-input.json")
        first = partial["traces"][0]["steps"][0]
        self.assertNotIn("db", first)
        first["db"] = {"refund_count": 0}
        with self.assertRaises(verify.Rejected):
            verify.check_partial(self.study, partial)
