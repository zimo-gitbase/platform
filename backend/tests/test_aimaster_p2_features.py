"""AI Master P2 功能测试：漂移检测 + 澄清卡片 + 前端 API。"""
import os
import tempfile
from pathlib import Path

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings

from apps.aimaster.platform_tools import (
    _file_content_hash,
    create_clarification_cards,
    create_requirements_batch,
    detect_requirement_drift,
)
from apps.projects.models import Project
from apps.requirements_mgmt.models import (
    Requirement,
    RequirementClarification,
    RequirementDriftAlert,
    RequirementEvidence,
    RequirementVersion,
)


class DriftDetectionTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("drift-user", password="x")
        self.project = Project.objects.create(name="漂移测试", key="DRIFT", owner=self.user)
        self.tmp = tempfile.mkdtemp()
        self._old_base = os.environ.get("PROJECT_BASE_DIR")
        os.environ["PROJECT_BASE_DIR"] = self.tmp

    def tearDown(self):
        if self._old_base is None:
            os.environ.pop("PROJECT_BASE_DIR", None)
        else:
            os.environ["PROJECT_BASE_DIR"] = self._old_base

    def _make_req_with_evidence(self, file_rel: str, line_number: int, snippet: str):
        req = Requirement.objects.create(
            project=self.project, code="REQ-D1", title="漂移需求", current_version=1
        )
        version = RequirementVersion.objects.create(
            requirement=req, version_no=1, content="需求内容", acceptance_criteria="", source="manual"
        )
        ev = RequirementEvidence.objects.create(
            requirement_version=version,
            file_path=file_rel,
            line_number=line_number,
            snippet=snippet,
            confidence="high",
            content_hash=_file_content_hash(file_rel, line_number),
        )
        return req, version, ev

    def test_detect_content_changed(self):
        rel = "src/service.py"
        target = Path(self.tmp) / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("def parse(url):\n    return url\n", encoding="utf-8")

        req, _, _ = self._make_req_with_evidence(rel, 1, "def parse(url):")

        # 修改代码内容
        target.write_text("def parse_v2(url):\n    return url\n", encoding="utf-8")

        result = detect_requirement_drift(self.project.id)
        self.assertTrue(result["ok"])
        self.assertGreaterEqual(result["alerts_count"], 1)
        self.assertTrue(
            RequirementDriftAlert.objects.filter(
                requirement=req, drift_type="content_changed"
            ).exists()
        )

    def test_detect_file_missing(self):
        rel = "src/gone.py"
        target = Path(self.tmp) / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("x = 1\n", encoding="utf-8")

        req, _, _ = self._make_req_with_evidence(rel, 1, "x = 1")
        target.unlink()

        result = detect_requirement_drift(self.project.id)
        self.assertTrue(result["ok"])
        self.assertTrue(
            RequirementDriftAlert.objects.filter(
                requirement=req, drift_type="file_missing"
            ).exists()
        )

    def test_detect_line_shifted(self):
        rel = "src/moved.py"
        target = Path(self.tmp) / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("def handle(req):\n    return req\n", encoding="utf-8")

        req, _, _ = self._make_req_with_evidence(rel, 1, "def handle(req):")

        # 在片段前插入内容，片段仍在文件中（行号偏移）
        target.write_text("# header\n# more\ndef handle(req):\n    return req\n", encoding="utf-8")

        result = detect_requirement_drift(self.project.id)
        self.assertTrue(result["ok"])
        self.assertTrue(
            RequirementDriftAlert.objects.filter(
                requirement=req, drift_type="line_shifted"
            ).exists()
        )

    def test_no_drift_when_unchanged(self):
        rel = "src/stable.py"
        target = Path(self.tmp) / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("def stable():\n    return 1\n", encoding="utf-8")

        self._make_req_with_evidence(rel, 1, "def stable():")

        result = detect_requirement_drift(self.project.id)
        self.assertTrue(result["ok"])
        self.assertEqual(result["alerts_count"], 0)

    def test_evidence_hash_stored_on_create(self):
        rel = "src/h.py"
        target = Path(self.tmp) / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("def foo():\n    pass\n", encoding="utf-8")

        document = "# 哈希测试\n\n## 模块A\n\n" + ("模块说明内容，覆盖目标、功能点、业务规则与异常边界。" * 30)
        requirements = [{
            "module": "模块A",
            "title": "功能点",
            "content": "触发条件：用户操作。处理：系统执行逻辑并保存结果。" * 10,
            "acceptance_criteria": "WHEN 用户操作 THE SYSTEM SHALL 保存结果并提示成功。",
            "evidences": [{"file_path": rel, "line_number": 1, "snippet": "def foo():"}],
            "confidence": "high",
        }]
        out = create_requirements_batch(
            self.project.id, requirements, doc_title="哈希测试", document_content=document
        )
        self.assertTrue(out["ok"], out)
        ev = RequirementEvidence.objects.filter(file_path=rel).first()
        self.assertIsNotNone(ev)
        self.assertTrue(ev.content_hash)

    def test_ears_warning_does_not_block_creation(self):
        """非 EARS 验收标准只是 warning，不应阻断落库，且警告应随成功结果返回。"""
        document = "# 警告测试\n\n## 模块B\n\n" + ("模块说明内容，覆盖目标、功能点、业务规则与异常边界。" * 30)
        requirements = [{
            "module": "模块B",
            "title": "功能点",
            "content": "触发条件：用户操作。处理：系统执行逻辑并保存结果。" * 10,
            "acceptance_criteria": "用户操作后系统保存结果并提示成功，失败时回滚并给出原因说明。",
            "evidences": [{"file_path": "src/warn.py", "line_number": 1, "snippet": "x = 1"}],
            "confidence": "medium",
        }]
        out = create_requirements_batch(
            self.project.id, requirements, doc_title="警告测试", document_content=document
        )
        self.assertTrue(out["ok"], out)
        self.assertTrue(out["warnings"])
        self.assertTrue(
            Requirement.objects.filter(project=self.project, title__contains="功能点").exists()
        )


class ClarificationCardTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("clar-user", password="x")
        self.project = Project.objects.create(name="澄清测试", key="CLAR", owner=self.user)

    def _req_with_open_questions(self, code: str, questions_block: str):
        req = Requirement.objects.create(
            project=self.project, code=code, title="澄清需求", current_version=1
        )
        RequirementVersion.objects.create(
            requirement=req,
            version_no=1,
            content=f"需求正文内容。\n\n待确认问题：\n{questions_block}",
            acceptance_criteria="WHEN 操作 THE SYSTEM SHALL 响应。",
            source="manual",
        )
        return req

    def test_create_cards_from_open_questions(self):
        req = self._req_with_open_questions("REQ-C1", "- 需确认各平台 API 密钥管理方式\n- 需确认缓存策略")

        result = create_clarification_cards(self.project.id)
        self.assertTrue(result["ok"])
        self.assertEqual(result["count"], 2)
        self.assertEqual(RequirementClarification.objects.filter(requirement=req).count(), 2)
        self.assertTrue(
            RequirementClarification.objects.filter(
                requirement=req, question__contains="API 密钥"
            ).exists()
        )

    def test_no_duplicate_cards(self):
        self._req_with_open_questions("REQ-C2", "- 需确认超时阈值")
        create_clarification_cards(self.project.id)
        second = create_clarification_cards(self.project.id)
        self.assertEqual(second["count"], 0)
        self.assertEqual(RequirementClarification.objects.count(), 1)


@override_settings(PLATFORM_AUTH_REQUIRED=False)
class ClarificationApiTests(TestCase):
    def setUp(self):
        from apps.core.api import current_operator
        from apps.projects.models import ProjectMember
        self.user = get_user_model().objects.create_user("api-user", password="x")
        self.project = Project.objects.create(name="API测试", key="API", owner=self.user)
        # 未鉴权请求下 current_operator 回退为平台首个用户，需将其纳入项目成员以通过写权限校验
        self.operator = current_operator(None)
        ProjectMember.objects.get_or_create(
            project=self.project, user=self.operator, defaults={"role": "owner"}
        )
        self.req = Requirement.objects.create(
            project=self.project, code="REQ-A1", title="API需求", current_version=1
        )
        self.version = RequirementVersion.objects.create(
            requirement=self.req, version_no=1, content="内容", acceptance_criteria="", source="manual"
        )

    def test_evidences_endpoint(self):
        RequirementEvidence.objects.create(
            requirement_version=self.version, file_path="a.py", line_number=1,
            snippet="x=1", confidence="high", content_hash="abc",
        )
        resp = self.client.get(f"/api/requirements/{self.req.id}/evidences")
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(len(data["evidences"]), 1)
        self.assertEqual(data["evidences"][0]["file_path"], "a.py")

    def test_answer_clarification_endpoint(self):
        card = RequirementClarification.objects.create(requirement=self.req, question="Q1?")
        resp = self.client.patch(
            f"/api/requirements/clarifications/{card.id}",
            data='{"answer": "答案内容"}',
            content_type="application/json",
        )
        self.assertEqual(resp.status_code, 200)
        card.refresh_from_db()
        self.assertEqual(card.status, "answered")
        self.assertEqual(card.answer, "答案内容")

    def test_answer_clarification_requires_write_permission(self):
        """非项目成员回答澄清卡片应返回 403，不得越权写入。"""
        other_owner = get_user_model().objects.create_user("other-owner", password="x")
        other_project = Project.objects.create(name="他人项目", key="OTHER", owner=other_owner)
        other_req = Requirement.objects.create(
            project=other_project, code="REQ-X1", title="他人需求", current_version=1
        )
        card = RequirementClarification.objects.create(requirement=other_req, question="Q?")
        resp = self.client.patch(
            f"/api/requirements/clarifications/{card.id}",
            data='{"answer": "越权答案"}',
            content_type="application/json",
        )
        self.assertEqual(resp.status_code, 403)
        card.refresh_from_db()
        self.assertEqual(card.status, "pending")
        self.assertEqual(card.answer, "")
