from django.db import models
from django.conf import settings
from apps.core.models import TimeStampedModel

class RequirementCaseLink(models.Model):
    """需求版本 ↔ 用例版本，挂钩必须带版本，不能只挂主表。"""
    requirement = models.ForeignKey("requirements_mgmt.Requirement", on_delete=models.CASCADE, related_name="case_links")
    requirement_version = models.PositiveIntegerField()
    testcase = models.ForeignKey("testcases.TestCase", on_delete=models.CASCADE, related_name="requirement_links")
    testcase_version = models.PositiveIntegerField()
    link_type = models.CharField(max_length=20, default="verify")
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)
    created_at = models.DateTimeField(auto_now_add=True)
    class Meta:
        unique_together = ("requirement", "requirement_version", "testcase", "testcase_version")

class CaseDefectLink(models.Model):
    """用例 ↔ BUG：由失败执行自动产生，也可手工补链。"""
    testcase = models.ForeignKey("testcases.TestCase", on_delete=models.CASCADE, related_name="defect_links")
    testcase_version = models.PositiveIntegerField()
    defect = models.ForeignKey("defects.Defect", on_delete=models.CASCADE, related_name="case_links")
    execution_result = models.ForeignKey("executions.ExecutionResult", null=True, blank=True, on_delete=models.SET_NULL)
    created_at = models.DateTimeField(auto_now_add=True)

class RequirementDefectLink(models.Model):
    """需求 ↔ BUG 直连快照：保证历史 BUG 对应的需求版本不随用例改版丢失。"""
    requirement = models.ForeignKey("requirements_mgmt.Requirement", on_delete=models.CASCADE, related_name="defect_links")
    requirement_version = models.PositiveIntegerField()
    defect = models.ForeignKey("defects.Defect", on_delete=models.CASCADE, related_name="requirement_links")
    via_testcase = models.ForeignKey("testcases.TestCase", null=True, blank=True, on_delete=models.SET_NULL)
    created_at = models.DateTimeField(auto_now_add=True)

class ImpactAnalysis(TimeStampedModel):
    """迭代变更影响分析：一次变更扩散出的受影响对象清单。"""
    project = models.ForeignKey("projects.Project", on_delete=models.CASCADE, related_name="impact_analyses")
    trigger_type = models.CharField(max_length=30)  # requirement_upgraded/case_changed/code_changed
    trigger_ref = models.CharField(max_length=100)
    affected = models.JSONField(default=list)  # [{type, id, version, action, assignee_id}]
    status = models.CharField(max_length=20, default="open")
