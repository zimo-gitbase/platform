"""流程级高阶场景生成。"""
import json

from django.test import TestCase as DjangoTestCase, Client, override_settings
from django.contrib.auth import get_user_model

from apps.projects.models import Project, BusinessFlow
from apps.testcases.models import TestCase


FLOW = {
    "name": "用户注册 → 登录", "entity": "users",
    "states": ["未注册", "已注册", "已登录"],
    "transitions": [{"from": "未注册", "to": "已注册", "action": "提交注册", "api": "POST /api/register"},
                    {"from": "已注册", "to": "已登录", "action": "登录", "api": "POST /api/login"}],
    "apis": ["POST /api/register", "POST /api/login", "GET /api/users/{id}"],
    "risks": ["重复注册", "登录态串号"], "source": "rule",
}


class ScenarioTest(DjangoTestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("sc", password="x")
        self.project = Project.objects.create(name="场景项目", key="SCN", owner=self.user)
        BusinessFlow.objects.create(project=self.project, source="rule", flows=[FLOW])

    @override_settings(PLATFORM_AUTH_REQUIRED=False)
    def test_generate_creates_multistep_case_and_dedupes(self):
        c = Client()
        r = c.post(f"/api/projects/{self.project.id}/scenarios/generate",
                   data=json.dumps({"limit": 5}), content_type="application/json")
        self.assertEqual(r.status_code, 201, r.content)
        body = r.json()
        self.assertEqual(len(body["created"]), 1)
        rec = body["created"][0]
        self.assertGreaterEqual(rec["steps"], 4)
        self.assertGreaterEqual(rec["chain"], 2)
        case = TestCase.objects.get(id=rec["id"])
        v = case.versions.get(version_no=1)
        self.assertIn("scenario", case.tags)
        self.assertEqual(v.test_data["request_chain"][0]["method"], "POST")
        self.assertTrue(any("校验最终状态" in (s.get("action") or "") for s in v.steps))
        r2 = c.post(f"/api/projects/{self.project.id}/scenarios/generate",
                    data="{}", content_type="application/json")
        self.assertEqual(r2.status_code, 200)
        self.assertEqual(r2.json()["created"], [])

    @override_settings(PLATFORM_AUTH_REQUIRED=False)
    def test_list_scenarios(self):
        Client().post(f"/api/projects/{self.project.id}/scenarios/generate",
                      data="{}", content_type="application/json")
        r = Client().get(f"/api/projects/{self.project.id}/scenarios/generate")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(len(r.json()["cases"]), 1)


# ---------------------------------------------------------------------------
# New tests for Task 10 enhancements
# ---------------------------------------------------------------------------

from apps.projects.scenarios import replace_resource_ids, generate_scenarios


FLOW_NO_APIS = {
    "name": "订单审批流",
    "entity": "orders",
    "states": ["待审批", "已审批", "已拒绝"],
    "transitions": [
        {"from": "待审批", "to": "已审批", "action": "审批通过"},   # no "api" key
        {"from": "待审批", "to": "已拒绝", "action": "审批拒绝"},   # no "api" key
    ],
    "apis": [],
    "risks": [],
    "source": "rule",
}


class ScenarioNoApisTest(DjangoTestCase):
    """业务流没有匹配接口时，仍能产出带 manual driver 的 TestCase。"""

    def setUp(self):
        self.user = get_user_model().objects.create_user("sc2", password="x")
        self.project = Project.objects.create(name="无接口项目", key="NOAPI", owner=self.user)
        BusinessFlow.objects.create(project=self.project, source="rule", flows=[FLOW_NO_APIS])

    def test_scenario_generated_without_apis(self):
        result = generate_scenarios(self.project, user=self.user)
        self.assertEqual(len(result["created"]), 1, result)
        case_info = result["created"][0]
        from apps.testcases.models import TestCaseVersion
        v = TestCaseVersion.objects.get(testcase_id=case_info["id"], version_no=1)
        chain = v.test_data["request_chain"]
        # 至少一个 step 有 driver=manual
        manual_steps = [s for s in chain if s.get("driver") == "manual"]
        self.assertGreater(len(manual_steps), 0, f"No manual steps found: {chain}")
        # test_data 有 incomplete 标记
        self.assertTrue(v.test_data.get("request_chain_incomplete"), v.test_data)


class ReplaceResourceIdsTest(DjangoTestCase):
    """replace_resource_ids 单元测试。"""

    def test_replace_resource_ids_numeric(self):
        chain = [
            {"method": "GET", "path": "/api/songs/123/", "note": "fetch"},
        ]
        updated, setup = replace_resource_ids(chain)
        self.assertEqual(len(updated), 1)
        # path 中数字被替换为占位符
        self.assertNotIn("123", updated[0]["path"])
        self.assertIn("{song_id}", updated[0]["path"])
        # setup 步骤存在
        self.assertEqual(len(setup), 1)
        self.assertEqual(setup[0]["action"], "create_resource")
        self.assertEqual(setup[0]["resource"], "song")
        self.assertEqual(setup[0]["store_as"], "song_id")

    def test_replace_resource_ids_no_change(self):
        chain = [
            {"method": "GET", "path": "/api/songs/", "note": "list"},
            {"method": "POST", "path": "/api/users/{id}/activate", "note": "activate"},
        ]
        updated, setup = replace_resource_ids(chain)
        # 无数字 ID，路径不变
        self.assertEqual(updated[0]["path"], "/api/songs/")
        self.assertEqual(updated[1]["path"], "/api/users/{id}/activate")
        self.assertEqual(setup, [])
