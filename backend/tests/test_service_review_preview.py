"""Tests for independent verification prompts, not observed business correctness."""
from pathlib import Path
from tempfile import TemporaryDirectory

from django.test import SimpleTestCase

from apps.requirements_mgmt.prd_engine import _attach_service_context


class ServiceReviewPreviewTests(SimpleTestCase):
    def test_diverse_preview_preserves_anchors_and_never_reports_actual_results(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "service.py").write_text("\n".join("record()" for _ in range(50)))
            def fact(kind, line, condition="quantity > 0", **extra):
                return dict(kind=kind, file_path="service.py", line_number=line,
                            detail=f"source {line}", condition=condition,
                            execution_state="unknown", **extra)
            rows = [fact("service_persistence", i) for i in range(1, 25)]
            rows += [fact("service_return", 30, "", dataflow={
                "return_anchors": [dict(file_path="service.py", line_number=41)]}),
                fact("service_calculation", 31), fact("service_raise", 32)]
            endpoint = dict(path="/api/resource", implementations=[{
                "source_id": 3, "repo_role": "backend", "method": "ANY", "service_facts": rows}])
            base = dict(content="original", acceptance_criteria="existing",
                        intent_status="unconfirmed", confidence="low",
                        semantic_kind="technical_lead", evidences=[], observations=[])
            _attach_service_context(endpoint, base, {3: root})
            self.assertEqual(len(base["observations"]), 12)
            self.assertEqual(base["service_observation_count"], len(rows))
            self.assertTrue({30,31,32} <= {x["line_number"] for x in base["observations"]})
            self.assertIn(41, [e["line_number"] for e in base["evidences"]])
            self.assertTrue(all(x["execution_state"] == "unknown" for x in base["observations"]))
            self.assertIn("不是已确认的验收标准", base["acceptance_criteria"])
            self.assertIn("先确认调用方法、入口与可达性", base["acceptance_criteria"])
            self.assertEqual(base["intent_status"], "unconfirmed")
            self.assertEqual(base["semantic_kind"], "technical_lead")
            self.assertTrue(all(v["content_hash"] for v in base["evidences"]))
