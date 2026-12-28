"""Recovery evidence is collected locally. A synthetic contract supplies expectations."""
import json
from pathlib import Path
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings

from apps.executions.models import ExecutionResult
from apps.flow_lab import probe
from apps.flow_lab.recovery import driver, windows
from apps.projects.models import Project, ProjectMember
from apps.requirements_mgmt.models import FlowStudy

HERE = Path(__file__).resolve().parents[2]/"examples/recovery-evidence"
SAME = dict(field="db.累计出库",other="api.累计出库",by=2,through=3)


@override_settings(PLATFORM_AUTH_REQUIRED=False)
class RecoveryTests(TestCase):
    def setUp(self):
        owner = get_user_model().objects.create(username="steven")
        self.project = Project.objects.create(name="退款",key="TICKET",owner=owner)
        self.base = f"/api/projects/{self.project.pk}/flows"
        self.rows = json.loads((HERE/"warehouse.json").read_text())["traces"]

    def post(self, url, data, status=200):
        response = self.client.post(url,data,content_type="application/json")
        self.assertEqual(response.status_code,status,response.content[:220])
        return response.json()

    def test_comparison_offline_history_and_revision(self):
        study = self.post(self.base,dict(adapter="import",traces=self.rows))
        path = f"{self.base}/{study['id']}"
        result = self.post(path+"/window",dict(spec=SAME,revision=1))
        analysis, = result["timeline"]["history"]
        self.assertEqual([r["status"] for r in analysis["rows"]],["relapse","stable","unknown","unknown"])
        self.assertEqual(analysis["rows"][0]["samples"][-1],dict(step=3,left=0,right=1,match=False))
        self.assertEqual(self.client.get(path).json()["timeline"],result["timeline"])
        self.post(path+"/window",dict(spec=SAME,revision=1),409)
        self.assertEqual(self.post(path+"/window",dict(spec=SAME,revision=2))["timeline"],result["timeline"])
        self.assertFalse(ExecutionResult.objects.exists())
        self.assertFalse(any(p.decision for p in self.project.behavior_reviews.all()))

    def test_unknown_bool_or_type_change_even_when_fields_match(self):
        for value in (True,"1"):
            step = self.rows[1]["steps"][2]
            step["db"]["累计出库"] = step["api"]["累计出库"] = value
            self.assertEqual(windows.compare(self.rows,SAME)["rows"][1]["status"],"unknown")

    def test_incomplete_crossmodule_evidence_overrides_apparent_equality(self):
        capture = json.loads((HERE.parents[1]/"docs/crossmodule-consistency/sample/study.json").read_text())
        spec = dict(field="ui.receipt_cents",other="db.refund_cents",by=3,through=4)
        full = next(t for t in capture["traces"] if t["key"]=="ticket-redelivery")
        verdict = windows.compare([full],spec)["rows"][0]
        self.assertEqual(verdict["status"],"unknown")
        self.assertIsNone(verdict["samples"][0]["match"])
        self.assertIn("回执丢失",verdict["samples"][0]["reason"])
        self.assertIs(verdict["samples"][1]["match"],False)
        partial = json.loads((HERE.parents[1]/"docs/crossmodule-consistency/sample/partial-input.json").read_text())
        partial["traces"][1]["steps"] *= 2
        study = self.post(self.base,dict(adapter="import",traces=partial["traces"]))
        result = self.post(f"{self.base}/{study['id']}/window",
                           dict(revision=1,spec=dict(field="ui.receipt_cents",other="reload.receipt_cents",by=1,through=2)))
        row = result["timeline"]["history"][0]["rows"][1]
        self.assertEqual(row["status"],"unknown")
        self.assertTrue(all(s.get("reason") and s["match"] is None for s in row["samples"]))

    def test_reject_bad_bounds_and_unobserved_fields(self):
        for change in [dict(by=False),dict(by=3),dict(through=21),dict(through="4"),dict(by=0),
                       dict(other="db.累计出库"),dict(other="ui.state"),dict(expected=0),
                       dict(field=[]),dict(field="db.未知"),dict(other={}),dict(code="invalid")]:
            with self.assertRaises(ValueError):
                windows.compare(self.rows,{**SAME,**change})
        for bad in [True,{},None,1.2,"1",2**54]:
            with self.assertRaises(ValueError):
                windows.compare(self.rows,dict(field="db.累计出库",by=2,through=3,expected=bad))

    def test_reject_unregistered_options_before_launch(self):
        with patch.object(probe,"chromium") as launch:
            for item in [dict(limit=4),dict(url="unknown"),dict(corrected=True),dict(depth=2,limit=3)]:
                self.post(self.base,dict(adapter=driver.ADAPTER,**item),400)
            launch.assert_not_called()
        with patch.object(probe,"chromium",side_effect=probe.Unavailable("缺少浏览器")):
            self.post(self.base,dict(adapter=driver.ADAPTER),503)
        self.assertFalse(FlowStudy.objects.exists())

    def test_viewer_cannot_collect_or_change_analysis(self):
        study = self.post(self.base,dict(adapter="import",traces=self.rows))
        viewer = get_user_model().objects.create(username="viewer")
        ProjectMember.objects.create(project=self.project,user=viewer,role="viewer")
        self.client.force_login(viewer)
        self.post(self.base,dict(adapter=driver.ADAPTER),403)
        self.post(f"{self.base}/{study['id']}/window",dict(revision=1,spec=SAME),403)
        self.assertEqual(FlowStudy.objects.get().revision,1)
