from django.db import models
from django.conf import settings
from apps.core.models import TimeStampedModel

class TestCase(TimeStampedModel):
    KIND = [("api","接口"),("ui","UI"),("app","App"),("other","其他")]
    project = models.ForeignKey("projects.Project", on_delete=models.CASCADE, related_name="testcases")
    code = models.CharField(max_length=32)  # TC-201
    title = models.CharField(max_length=300)
    kind = models.CharField(max_length=10, choices=KIND)
    maintainer = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="maintained_cases")
    iteration = models.ForeignKey("projects.Iteration", null=True, blank=True, on_delete=models.SET_NULL)
    current_version = models.PositiveIntegerField(default=1)
    status = models.CharField(max_length=20, choices=[("draft","草稿"),("active","启用"),("needs_review","待复核-受需求变更影响"),("disabled","停用")], default="draft")
    class Meta:
        unique_together = ("project", "code")

class TestCaseVersion(models.Model):
    testcase = models.ForeignKey(TestCase, on_delete=models.CASCADE, related_name="versions")
    version_no = models.PositiveIntegerField()
    preconditions = models.TextField(blank=True)
    steps = models.JSONField(default=list)       # [{step, expect}]
    test_data = models.JSONField(default=dict)
    change_note = models.CharField(max_length=500, blank=True)
    source = models.CharField(max_length=20, default="manual")  # ai_generated/manual/edit/restore
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)
    created_at = models.DateTimeField(auto_now_add=True)
    class Meta:
        unique_together = ("testcase", "version_no")
class TestDataBatch(TimeStampedModel):
    """测试数据工厂批次：按 run 标记造数，执行后可按批次/run 清理。"""
    project = models.ForeignKey("projects.Project", on_delete=models.CASCADE, related_name="testdata_batches")
    kind = models.CharField(max_length=30)  # user / order / product / address
    run_id = models.CharField(max_length=64, db_index=True)
    count = models.PositiveIntegerField()
    records = models.JSONField(default=list)
    created_by = models.ForeignKey("auth.User", null=True, on_delete=models.SET_NULL)
