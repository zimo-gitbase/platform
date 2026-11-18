"""AI 助手（全局只读问答）测试：证据包接地、项目隔离、未配置回退。

LLM 用桩替身：捕获实际发送给模型的证据包，断言只含当前项目数据；
助手为只读层，断言问答不产生任何数据写入。
"""
import json
from unittest import mock

from django.test import TestCase as DjangoTestCase, Client

from apps.core import llm as llm_module


class AssistantTest(DjangoTestCase):
    def setUp(self):
        self.client = Client()
        resp = self.client.post("/api/projects/", data=json.dumps({"name": "助手甲", "key": "ASTA"}),
                                content_type="application/json")
        self.pa = resp.json()["id"]
        resp = self.client.post("/api/projects/", data=json.dumps({"name": "助手乙", "key": "ASTB"}),
                                content_type="application/json")
        self.pb = resp.json()["id"]
        from apps.projects.models import Project
        from apps.requirements_mgmt.models import Requirement
        from apps.testcases.models import TestCase
        from apps.defects.models import Defect
        pa = Project.objects.get(id=self.pa)
        pb = Project.objects.get(id=self.pb)
        Requirement.objects.create(project=pa, code="REQ-101", title="登录需求")
        TestCase.objects.create(project=pa, code="TC-201", title="登录成功用例", kind="api")
        Defect.objects.create(project=pa, code="BUG-001", title="登录超时", severity="critical")
        Defect.objects.create(project=pb, code="BUG-999", title="别项目缺陷", severity="critical")
        self.captured = {}

    def _fake_chat_text(self, system, messages, timeout=120):
        self.captured["system"] = system
        self.captured["messages"] = messages
        return "结论：未关闭高危是 BUG-001 登录超时。（AI 判断）优先处理它。"

    def test_grounded_and_project_isolated(self):
        with mock.patch.object(llm_module, "configured", return_value=True), \
             mock.patch.object(llm_module, "resolve_model", return_value="m1"), \
             mock.patch.object(llm_module, "chat_text", side_effect=self._fake_chat_text):
            resp = self.client.post("/api/assistant/chat", data=json.dumps(
                {"project_id": self.pa, "question": "先处理哪个缺陷？"}),
                content_type="application/json")
        data = resp.json()
        self.assertEqual(data["model"], "m1")
        self.assertIn("BUG-001", data["answer"])
        self.assertIn("BUG-001", data["sources"])
        self.assertIn("REQ-101", data["sources"])  # 无用例关联的需求缺口也被纳入证据
        sent = json.dumps(self.captured["messages"], ensure_ascii=False)
        self.assertIn("BUG-001", sent)
        self.assertIn("REQ-101", sent)
        self.assertNotIn("BUG-999", sent)  # 项目隔离：乙项目数据绝不进甲的证据包
        self.assertIn("只读", self.captured["system"])
        # 只读：问答后数据量不变
        from apps.defects.models import Defect
        self.assertEqual(Defect.objects.count(), 2)

    def test_unconfigured(self):
        with mock.patch.object(llm_module, "configured", return_value=False):
            resp = self.client.post("/api/assistant/chat", data=json.dumps(
                {"project_id": self.pa, "question": "状态如何？"}),
                content_type="application/json")
        self.assertIn("未配置", resp.json()["error"])

    def test_missing_question(self):
        resp = self.client.post("/api/assistant/chat", data=json.dumps(
            {"project_id": self.pa, "question": "  "}), content_type="application/json")
        self.assertIn("question", resp.json()["error"])
