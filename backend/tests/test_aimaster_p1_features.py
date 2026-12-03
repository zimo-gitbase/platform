"""AI Master P1 功能测试：review_requirement_spec + EARS 验证。"""
from django.contrib.auth import get_user_model
from django.test import TestCase

from apps.aimaster.platform_tools import review_requirement_spec, validate_ears_syntax
from apps.projects.models import Project
from apps.requirements_mgmt.models import (
    Requirement,
    RequirementDocument,
    RequirementEvidence,
    RequirementReviewIssue,
    RequirementVersion,
)


class ReviewRequirementSpecTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("reviewer", password="x")
        self.project = Project.objects.create(name="复核测试", key="REVIEW", owner=self.user)

    def test_review_detects_missing_evidence(self):
        """测试：检测缺少证据链的需求。"""
        # 创建一个没有证据链的需求
        doc = RequirementDocument.objects.create(
            project=self.project,
            title="测试文档",
            content="# 测试",
        )
        req = Requirement.objects.create(
            project=self.project,
            code="REQ-001",
            title="测试需求",
            current_version=1,
        )
        RequirementVersion.objects.create(
            requirement=req,
            version_no=1,
            content="这是一个测试需求",
            acceptance_criteria="系统应当返回结果",
            source="manual",
        )

        # 执行复核
        result = review_requirement_spec(self.project.id)

        self.assertTrue(result["ok"])
        self.assertGreater(result["issues_found"], 0)

        # 检查是否检测到无证据问题
        issues = RequirementReviewIssue.objects.filter(requirement=req)
        self.assertTrue(issues.filter(category="no_evidence").exists())

    def test_review_validates_evidence_file_exists(self):
        """测试：验证证据文件是否存在。"""
        req = Requirement.objects.create(
            project=self.project,
            code="REQ-002",
            title="测试需求2",
            current_version=1,
        )
        version = RequirementVersion.objects.create(
            requirement=req,
            version_no=1,
            content="需求内容",
            acceptance_criteria="WHEN 用户提交 THE SYSTEM SHALL 返回结果",
            source="manual",
        )

        # 创建一个指向不存在文件的证据
        RequirementEvidence.objects.create(
            requirement_version=version,
            file_path="nonexistent/file.py",
            line_number=100,
            confidence="high",
        )

        result = review_requirement_spec(self.project.id)

        self.assertTrue(result["ok"])
        # 应该检测到文件不存在的问题
        issues = RequirementReviewIssue.objects.filter(
            requirement=req,
            category="no_evidence",
            description__contains="文件不存在"
        )
        self.assertTrue(issues.exists())

    def test_review_detects_untestable_acceptance_criteria(self):
        """测试：检测不可测试的验收标准。"""
        req = Requirement.objects.create(
            project=self.project,
            code="REQ-003",
            title="测试需求3",
            current_version=1,
        )
        version = RequirementVersion.objects.create(
            requirement=req,
            version_no=1,
            content="需求内容很长很长很长很长很长很长很长很长很长很长很长",
            acceptance_criteria="这个功能应该很好用",  # 不可观察的描述
            source="manual",
        )
        RequirementEvidence.objects.create(
            requirement_version=version,
            file_path="backend/apps/projects/models.py",
            confidence="high",
        )

        result = review_requirement_spec(self.project.id)

        self.assertTrue(result["ok"])
        # 应该检测到不可测试的问题
        issues = RequirementReviewIssue.objects.filter(
            requirement=req,
            category="untestable"
        )
        self.assertTrue(issues.exists())

    def test_review_detects_ui_description_as_requirement(self):
        """测试：检测 UI 描述冒充需求。"""
        req = Requirement.objects.create(
            project=self.project,
            code="REQ-004",
            title="UI 需求",
            current_version=1,
        )
        version = RequirementVersion.objects.create(
            requirement=req,
            version_no=1,
            content="页面有一个按钮、一个输入框、一个下拉框和一个表格，用户可以点击按钮提交数据",  # 大量UI关键词
            acceptance_criteria="界面美观易用",
            source="manual",
        )
        RequirementEvidence.objects.create(
            requirement_version=version,
            file_path="frontend/src/views/Test.vue",
            confidence="high",
        )

        result = review_requirement_spec(self.project.id)

        self.assertTrue(result["ok"])
        # 应该检测到 UI 描述问题
        issues = RequirementReviewIssue.objects.filter(
            requirement=req,
            category="ui_description"
        )
        self.assertTrue(issues.exists())

    def test_review_detects_scenario_gap(self):
        """测试：检测场景缺口（只有正常场景）。"""
        req = Requirement.objects.create(
            project=self.project,
            code="REQ-005",
            title="登录需求",
            current_version=1,
        )
        version = RequirementVersion.objects.create(
            requirement=req,
            version_no=1,
            content="用户输入用户名和密码后，系统验证成功则登录成功，跳转到首页。",  # 只有正常场景
            acceptance_criteria="WHEN 用户输入正确凭证 THE SYSTEM SHALL 返回登录成功",
            source="manual",
        )
        RequirementEvidence.objects.create(
            requirement_version=version,
            file_path="backend/apps/auth/views.py",
            confidence="high",
        )

        result = review_requirement_spec(self.project.id)

        self.assertTrue(result["ok"])
        # 应该检测到场景缺口
        issues = RequirementReviewIssue.objects.filter(
            requirement=req,
            category="scenario_gap"
        )
        self.assertTrue(issues.exists())

    def test_review_is_idempotent_for_open_issues(self):
        """复核是幂等全量重扫：重复执行不应堆积重复的 open 问题。"""
        req = Requirement.objects.create(
            project=self.project,
            code="REQ-IDEMP",
            title="幂等需求",
            current_version=1,
        )
        RequirementVersion.objects.create(
            requirement=req,
            version_no=1,
            content="需求内容",
            acceptance_criteria="系统应当返回结果",
            source="manual",
        )

        first = review_requirement_spec(self.project.id)
        count_first = RequirementReviewIssue.objects.filter(requirement=req, status="open").count()
        self.assertGreater(count_first, 0)

        second = review_requirement_spec(self.project.id)
        count_second = RequirementReviewIssue.objects.filter(requirement=req, status="open").count()
        self.assertEqual(count_first, count_second)
        self.assertEqual(first["issues_found"], second["issues_found"])

    def test_review_preserves_resolved_history(self):
        """重扫只清理 open 问题，已解决（resolved）的问题应保留为历史。"""
        req = Requirement.objects.create(
            project=self.project,
            code="REQ-HIST",
            title="历史需求",
            current_version=1,
        )
        RequirementVersion.objects.create(
            requirement=req,
            version_no=1,
            content="需求内容",
            acceptance_criteria="系统应当返回结果",
            source="manual",
        )
        review_requirement_spec(self.project.id)
        old_issue = RequirementReviewIssue.objects.filter(requirement=req, status="open").first()
        self.assertIsNotNone(old_issue)
        old_issue.status = "resolved"
        old_issue.save()

        review_requirement_spec(self.project.id)

        old_issue.refresh_from_db()
        self.assertEqual(old_issue.status, "resolved")
        # 重扫应为当前仍存在的问题重新开一条 open 记录
        self.assertTrue(
            RequirementReviewIssue.objects.filter(requirement=req, status="open").exists()
        )


class EARSValidationTests(TestCase):
    def test_valid_ears_event_driven(self):
        """测试：有效的 EARS Event-driven 句式。"""
        result = validate_ears_syntax(
            "WHEN user submits valid data THE system SHALL save the record"
        )
        self.assertTrue(result["valid"])
        self.assertEqual(result["pattern"], "EARS")

    def test_valid_ears_state_driven(self):
        """测试：有效的 EARS State-driven 句式。"""
        result = validate_ears_syntax(
            "WHILE the system is in maintenance mode THE system SHALL reject new requests"
        )
        self.assertTrue(result["valid"])
        self.assertEqual(result["pattern"], "EARS")

    def test_valid_ears_unwanted(self):
        """测试：有效的 EARS Unwanted 句式。"""
        result = validate_ears_syntax(
            "IF invalid data is detected THEN THE system SHALL return error message"
        )
        self.assertTrue(result["valid"])
        self.assertEqual(result["pattern"], "EARS")

    def test_valid_bdd_format(self):
        """测试：有效的 BDD 格式。"""
        result = validate_ears_syntax("""
Given the user is logged in
When the user clicks submit button
Then the system should save the data
        """)
        self.assertTrue(result["valid"])
        self.assertEqual(result["pattern"], "BDD")

    def test_valid_chinese_ears(self):
        """测试：有效的中文 EARS 句式。"""
        result = validate_ears_syntax(
            "当用户提交表单时，系统应当保存数据并返回成功提示"
        )
        self.assertTrue(result["valid"])
        self.assertEqual(result["pattern"], "EARS_Chinese")

    def test_invalid_format(self):
        """测试：无效格式。"""
        result = validate_ears_syntax("这个功能应该很好用")
        self.assertFalse(result["valid"])
        self.assertIn("message", result)
        self.assertIn("suggestion", result)

    def test_empty_criteria(self):
        """测试：空验收标准。"""
        result = validate_ears_syntax("")
        self.assertFalse(result["valid"])
        self.assertIn("为空", result["message"])
