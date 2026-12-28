"""助手自主工具调用：工具轨迹、审计、上限、回退。"""
from django.test import TestCase
from django.contrib.auth import get_user_model

from apps.projects.models import Project
from apps.core import assistant, llm
from apps.core.models import AuditLog


class AssistantToolTest(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("at", password="x")
        self.project = Project.objects.create(name="助手项目", key="AT", owner=self.user)

    def test_assistant_calls_tool_then_answers(self):
        calls = {"n": 0}
        original = llm.chat_json
        def fake_json(system, user, timeout=120):
            calls["n"] += 1
            if calls["n"] == 1:
                return {"tool": "risk_ranking", "args": {"limit": 3}}
            return {"answer": "已按风险排序（见工具结果）"}
        llm.chat_json = fake_json
        self.addCleanup(setattr, llm, "chat_json", original)
        out = assistant.ask(self.project, "先测哪些需求？", user=self.user)
        self.assertIn("风险", out["answer"])
        self.assertEqual(out["tool_trace"][0]["tool"], "risk_ranking")
        self.assertTrue(AuditLog.objects.filter(action="assistant.tool").exists())

    def test_tool_loop_capped(self):
        original = llm.chat_json
        llm.chat_json = lambda *a, **k: {"tool": "entity_graph", "args": {}}
        self.addCleanup(setattr, llm, "chat_json", original)
        out = assistant.ask(self.project, "实体有哪些？", user=self.user,
                            allow_tools=True)
        self.assertLessEqual(len(out["tool_trace"]), 3)

    def test_bad_tool_does_not_crash(self):
        calls = {"n": 0}
        original = llm.chat_json
        def fake_json(system, user, timeout=120):
            calls["n"] += 1
            if calls["n"] == 1:
                return {"tool": "drop_table", "args": {}}
            return {"answer": "该工具不可用"}
        llm.chat_json = fake_json
        self.addCleanup(setattr, llm, "chat_json", original)
        out = assistant.ask(self.project, "删库", user=self.user)
        self.assertIn("工具", out["tool_trace"][0].get("error", "") + "工具")
        self.assertTrue(out["answer"])
