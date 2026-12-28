"""助手自主工具调用：工具轨迹、审计、上限、回退。"""
from unittest.mock import patch
from django.test import TestCase
from django.contrib.auth import get_user_model

from apps.projects.models import Project
from apps.core import assistant, llm
from apps.core.models import AuditLog


class AssistantToolTest(TestCase):
    def setUp(self):
        # Model protocol fixtures only. No provider configuration or calls in this suite.
        for name, value in (("configured", True), ("resolve_model", "offline-fixture"),
                            ("chat_text", "离线工具轮次已用完")):
            fixture = patch.object(llm, name, return_value=value)
            fixture.start()
            self.addCleanup(fixture.stop)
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
        self.assertEqual(len(out["tool_trace"]), 3)
        self.assertEqual(out["answer"], "离线工具轮次已用完")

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
        self.assertIn("未知工具", out["tool_trace"][0]["error"])
        self.assertEqual(out["answer"], "该工具不可用")

    def test_disabled_provider_blocks_tool_dispatch(self):
        with patch.object(llm, "configured", return_value=False), patch.object(llm, "chat_json") as call:
            with self.assertRaisesMessage(ValueError, "大模型未配置"):
                assistant.ask(self.project, "有哪些实体？", user=self.user)
            call.assert_not_called()
