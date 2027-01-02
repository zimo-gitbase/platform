from django.db import models
from apps.core.project_visibility import VisibleProjectManager
from django.conf import settings
from apps.core.models import TimeStampedModel

class TestCodeArtifact(TimeStampedModel):
    """一份测试代码 ↔ 一条用例（经用例可达需求与 BUG）。"""
    objects = VisibleProjectManager('testcase__project')
    all_objects = models.Manager()
    testcase = models.ForeignKey("testcases.TestCase", on_delete=models.CASCADE, related_name="code_artifacts")
    kind = models.CharField(max_length=10, choices=[("api","接口 pytest+requests"),("ui","UI PO+Playwright"),("app","App Appium")])
    language = models.CharField(max_length=5, choices=[("py","Python/pytest"),("ts","TypeScript/Playwright Test")], default="py")
    file_path = models.CharField(max_length=300)  # 生成代码在代码仓内的相对路径
    current_version = models.PositiveIntegerField(default=1)
    status = models.CharField(max_length=20, choices=[("fresh","最新"),("stale","已过期-用例/需求已改版"),("needs_review","待复核")], default="fresh")

class CodeVersion(models.Model):
    """代码版本：生成/编辑/恢复都只新增版本，恢复=复制旧版为新版。"""
    objects = VisibleProjectManager('artifact__testcase__project')
    all_objects = models.Manager()
    artifact = models.ForeignKey(TestCodeArtifact, on_delete=models.CASCADE, related_name="versions")
    version_no = models.PositiveIntegerField()
    content = models.TextField()
    based_on_testcase_version = models.PositiveIntegerField()
    source = models.CharField(max_length=20, choices=[("ai_generated","AI生成"),("manual_edit","在线编辑"),("restore","恢复历史"),("regenerated","重新生成")])
    restored_from = models.PositiveIntegerField(null=True, blank=True)
    change_note = models.CharField(max_length=500, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)
    created_at = models.DateTimeField(auto_now_add=True)
    class Meta:
        unique_together = ("artifact", "version_no")

class DebugRun(TimeStampedModel):
    objects = VisibleProjectManager('artifact__testcase__project')
    all_objects = models.Manager()
    artifact = models.ForeignKey(TestCodeArtifact, on_delete=models.CASCADE, related_name="debug_runs")
    code_version = models.PositiveIntegerField()
    environment = models.CharField(max_length=100, default="test")
    stdout = models.TextField(blank=True)
    stderr = models.TextField(blank=True)
    exit_code = models.IntegerField(null=True)
    status = models.CharField(max_length=20, default="running")
