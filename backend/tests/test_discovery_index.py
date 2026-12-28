import json
import tempfile
from pathlib import Path

from django.contrib.auth import get_user_model
from django.test import TestCase

from apps.projects.models import Project
from apps.requirements_mgmt.mining_service import execute_mining_pipeline
from apps.requirements_mgmt.models import ProjectCodeSource, RequirementMiningRun
from apps.requirements_mgmt.product_facts import build_index


class EvidenceIndexTests(TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.project = Project.objects.create(name="local", key="FI",owner=get_user_model().objects.create(username="steven"))
        ProjectCodeSource.objects.create(project=self.project, name="src", role="fullstack",
                                         source_type="local", local_path=str(self.root))

    def run_index(self):
        run = execute_mining_pipeline(self.project, RequirementMiningRun.objects.create(project=self.project),
                                      include_unconfirmed=True)
        self.assertEqual(run.status, "done", run.error)
        report = self.client.get(f"/api/requirements/mining-runs/{run.id}").json()
        return report["cross_verify_report"]["fact_index"], report["draft_requirements"]

    def test_evidence_lineage_and_no_inferred_test_results(self):
        api = self.root / "main.py"
        api.write_text('@app.get("/api/list")\ndef items():\n    return []\n')
        (self.root / "index.html").write_text('<h1>查看明细</h1><script>fetch("/api/list")</script>')
        (self.root / "schema.sql").write_text('CREATE TABLE entries (id integer);')
        (self.root / "test_list.py").write_text('def test_list():\n    client.get("/api/list")\n    client.post("/api/list")\n')
        (self.root / "openapi.json").write_text(json.dumps({"openapi":"3.0.3","paths":{"/api/list":{"get":{
            "parameters":[{"name":"region","required":True}],"responses":{"200":{}}}}}}))
        idx, drafts = self.run_index()
        self.assertGreater(idx["unlinked"],0)
        facts = idx["facts"]
        row = next(d for d in drafts if d["target_ref"]=="/api/list")
        self.assertEqual(row["review_state"],"inference")
        self.assertEqual({f["kind"] for f in facts if f["id"] in row["fact_ids"]},
                         {"后端声明","前端调用","测试调用","接口契约"})
        self.assertIn("region", next(f["detail"] for f in facts if f["kind"]=="接口契约"))
        self.assertTrue(any(f["links"] for f in facts if f["kind"]=="界面声明"))
        self.assertTrue(any(f["kind"]=="数据结构" for f in facts))
        self.assertFalse(next(f["links"] for f in facts if f.get("operation")=="POST /api/list"))
        self.assertFalse(any(e["source_type"]=="code_test" for e in row["evidences"]))
        api.write_text(api.read_text()+"# changed\n")
        newer, _ = self.run_index()
        old = next(f for f in facts if f["kind"]=="后端声明")
        new = next(f for f in newer["facts"] if f["kind"]=="后端声明")
        self.assertEqual(old["id"],new["id"])
        self.assertNotEqual(old["version"],new["version"])
        saved = RequirementMiningRun.objects.get(id=idx["run_id"]).cross_verify_report
        self.assertEqual(saved["fact_index"],idx)

    def test_runtime_projection_keeps_observations_separate(self):
        index = build_index([],{"pages_done":2,
            "network":[{"method":"GET","path":"/api/items?unused=1","status":None}],
            "ax":[{"headings":["选择区域"],"signature":"a","aria_excerpt":"discard"}],
            "transitions":[{"from_sig":"a","to_sig":"b","action":"切换"}]},[],{},7)
        self.assertEqual({f["kind"] for f in index["facts"]},{"网络观察","页面观察","状态观察"})
        self.assertNotIn("discard",str(index))
        self.assertNotIn("unused",str(index))
        self.assertIn("响应 未知",str(index))
