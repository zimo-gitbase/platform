"""阶段 2 设计器：实体图、风险排序、风险驱动计划、数据断言校验。"""
import json
from unittest.mock import patch
from django.test import TestCase
from django.contrib.auth import get_user_model

from apps.projects.models import Project, DiscoveredApi
from apps.projects import knowledge, flows, risk
from apps.requirements_mgmt.models import Requirement, RequirementVersion
from apps.testcases.models import TestCase as CaseModel, TestCaseVersion
from apps.traceability.models import RequirementCaseLink, RequirementDefectLink
from apps.defects.models import Defect
from apps.core import ai_actions, llm


class DesignerTest(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("des", password="x")
        self.project = Project.objects.create(name="设计项目", key="DES", owner=self.user)
        self.req_a = Requirement.objects.create(project=self.project, code="REQ-001", title="歌单同步",
                                                current_version=1, status="active")
        RequirementVersion.objects.create(requirement=self.req_a, version_no=1,
                                          content="同步歌单，写 playlists 与 playlist_tracks", source="manual")
        self.req_b = Requirement.objects.create(project=self.project, code="REQ-002", title="关于页面文案",
                                                current_version=1, status="active")
        RequirementVersion.objects.create(requirement=self.req_b, version_no=1,
                                          content="文案展示", source="manual")
        self.case = CaseModel.objects.create(project=self.project, code="TC-001", title="歌单 · 正常 · 成功",
                                             kind="api", current_version=1, status="active")
        TestCaseVersion.objects.create(testcase=self.case, version_no=1,
                                       steps=[{"action": "同步", "expected": "成功"}])
        RequirementCaseLink.objects.create(requirement=self.req_a, requirement_version=1,
                                           testcase=self.case, testcase_version=1)
        self.defect = Defect.objects.create(project=self.project, code="BUG-001", title="同步丢数据",
                                            severity="major", status="new", current_version=1)
        RequirementDefectLink.objects.create(requirement=self.req_a, requirement_version=1, defect=self.defect)
        DiscoveredApi.objects.create(project=self.project, method="GET", path="/api/playlists",
                                     summary="歌单", source="openapi", fingerprint="d" * 32)

    def test_entity_graph_edges(self):
        tables = [
            {"name": "public.playlists", "columns": [{"name": "id", "type": "uuid"}]},
            {"name": "public.playlist_tracks", "columns": [
                {"name": "playlist_id", "type": "uuid"}, {"name": "track_id", "type": "uuid"}]},
            {"name": "public.tracks", "columns": [{"name": "id", "type": "uuid"}]},
        ]
        graph = flows.build_entity_graph(tables, [{"method": "GET", "path": "/api/playlists"}])
        edges = {(e["from"], e["to"], e["via"]) for e in graph["edges"]}
        self.assertIn(("public.playlist_tracks", "public.playlists", "playlist_id"), edges)
        self.assertIn(("public.playlist_tracks", "public.tracks", "track_id"), edges)
        playlists = next(n for n in graph["nodes"] if n["table"] == "public.playlists")
        self.assertIn("GET /api/playlists", playlists["apis"])

    def test_risk_ranks_defect_heavy_first(self):
        rows = risk.rank(self.project)
        self.assertEqual(rows[0]["requirement"]["code"], "REQ-001")
        self.assertTrue(any("历史缺陷" in r for r in rows[0]["reasons"]))
        rows_b = next(r for r in rows if r["requirement"]["code"] == "REQ-002")
        self.assertLess(rows_b["score"], rows[0]["score"])

    def test_coverage_plan_uses_risk_order(self):
        original = llm.chat_json
        llm.chat_json = lambda *a, **k: None
        self.addCleanup(setattr, llm, "chat_json", original)
        out = ai_actions.coverage_plan(self.project, limit=2)
        self.assertEqual(out["source"], "rule")
        self.assertEqual(out["plan"][0]["code"], "REQ-002")  # REQ-001 已覆盖，风险最高的未覆盖是 002
        self.assertTrue(out["plan"][0]["why"])

    def test_flows_rule_and_llm_fallback(self):
        knowledge.build(self.project)
        snap = knowledge.latest(self.project)
        snap.sections["entity_graph"] = {"nodes": [
            {"table": "playlists", "columns": 2, "apis": ["GET /api/playlists"]},
            {"table": "playlist_tracks", "columns": 3, "apis": []},
        ], "edges": [{"from": "playlist_tracks", "to": "playlists", "via": "playlist_id"}]}
        snap.sections["state_candidates"] = [{"code": "REQ-001", "title": "歌单同步", "states": ["同步"]}]
        snap.save(update_fields=["sections"])
        out = flows.generate_flows(self.project, use_llm=False)
        self.assertEqual(out["source"], "rule")
        self.assertTrue(any("数据流转" in f["name"] for f in out["flows"]))
        self.assertTrue(any(f["states"] for f in out["flows"]))

        original = llm.chat_json
        llm.chat_json = lambda *a, **k: {"flows": [{"name": "同步歌单", "entity": "playlists",
                                                    "states": ["未同步", "已同步"],
                                                    "transitions": [{"from": "未同步", "to": "已同步",
                                                                     "action": "触发同步", "api": "GET /api/playlists"}],
                                                    "apis": ["GET /api/playlists"], "risks": ["重复同步"]}]}
        self.addCleanup(setattr, llm, "chat_json", original)
        with patch.object(llm, "configured", return_value=False):
            self.assertEqual(flows.generate_flows(self.project, use_llm=True)["source"], "rule")
        with patch.object(llm, "configured", return_value=True):
            out = flows.generate_flows(self.project, use_llm=True)
        self.assertEqual(out["source"], "llm")
        self.assertEqual(out["flows"][0]["name"], "同步歌单")

    def test_regression_pick_selects_changed_and_p0(self):
        from apps.projects import regression
        p0 = CaseModel.objects.create(project=self.project, code="TC-002", title="核心 · 正常 · 成功",
                                      kind="api", current_version=1, status="active", priority="P0")
        out = regression.pick(self.project, since_days=14)
        codes = [c["code"] for c in out["cases"]]
        self.assertIn("TC-001", codes)   # 关联的需求今天创建（视为变更）
        self.assertIn("TC-002", codes)   # P0
        row = next(c for c in out["cases"] if c["code"] == "TC-001")
        self.assertTrue(any("变更" in r for r in row["reasons"]))

    def test_pairwise_covers_all_pairs(self):
        from apps.projects.combos import pairwise
        factors = [{"name": "输入", "values": ["正常", "缺失", "空", "超长"]},
                   {"name": "角色", "values": ["未登录", "用户", "Owner"]},
                   {"name": "状态", "values": ["初始", "已存在"]}]
        rows = pairwise(factors)
        self.assertLess(len(rows), 4 * 3 * 2)
        for i in range(len(factors)):
            for j in range(i + 1, len(factors)):
                seen = {(r[factors[i]["name"]], r[factors[j]["name"]]) for r in rows}
                for a in factors[i]["values"]:
                    for b in factors[j]["values"]:
                        self.assertIn((a, b), seen)

    def test_design_matrix_endpoint(self):
        from django.test import Client
        client = Client()
        with self.settings(PLATFORM_AUTH_REQUIRED=False):
            r = client.post(f"/api/projects/{self.project.id}/design-matrix",
                            data=json.dumps({"factors": [{"name": "a", "values": ["1", "2"]},
                                                         {"name": "b", "values": ["x", "y"]}]}),
                            content_type="application/json")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["count"], 4)

    def test_retrieve_includes_rejected_reasons(self):
        from apps.testcases.models import CaseReview
        knowledge.build(self.project)
        CaseReview.objects.create(case=self.case, action="reject", note="步骤不可执行，缺少数据")
        text, refs = knowledge.retrieve(self.project, "歌单 同步")
        self.assertIn("被退回", text)
        self.assertIn("步骤不可执行", text)
        self.assertTrue(any(r == f"case:{self.case.code}" for r in refs))

    def test_data_checks_validated_against_knowledge(self):
        # 建知识：两张表
        knowledge.build(self.project, code_path="")
        snap = knowledge.latest(self.project)
        snap.sections["data_model"] = [
            {"name": "playlists", "columns": [{"name": "id", "type": "uuid"}], "source": "test"},
            {"name": "tracks", "columns": [{"name": "id", "type": "uuid"}], "source": "test"},
        ]
        snap.save(update_fields=["sections"])
        captured = {}
        original = llm.chat_json
        def fake(system, user, timeout=120):
            captured["prompt"] = user
            return {"cases": [{"title": "歌单 · 同步 · 落库正确", "kind": "api",
                               "steps": [{"action": "同步", "expected": "成功"}],
                               "data_checks": [
                                   {"table": "playlists", "assert": "新增一行"},
                                   {"table": "ghost_table", "assert": "不该存在"},
                               ]}]}
        llm.chat_json = fake
        self.addCleanup(setattr, llm, "chat_json", original)
        out = ai_actions.generate_cases_for_requirement(self.req_a, create=True, user=self.user)
        self.assertEqual(out["source"], "llm")
        self.assertIn("项目知识库", captured["prompt"])
        case = CaseModel.objects.get(id=out["cases"][0]["id"])
        checks = (case.versions.first().test_data or {}).get("data_checks")
        self.assertEqual(checks, [{"table": "playlists", "assert": "新增一行"}])
