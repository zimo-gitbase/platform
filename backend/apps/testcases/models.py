from django.db import models
from apps.core.project_visibility import VisibleProjectManager
from django.conf import settings
from apps.core.models import TimeStampedModel

class TestCase(TimeStampedModel):
    objects = VisibleProjectManager('project')
    all_objects = models.Manager()
    KIND = [("api","接口"),("ui","UI"),("app","App"),("other","其他")]
    project = models.ForeignKey("projects.Project", on_delete=models.CASCADE, related_name="testcases")
    code = models.CharField(max_length=32)  # TC-201
    title = models.CharField(max_length=300)
    kind = models.CharField(max_length=10, choices=KIND)
    module = models.CharField(max_length=120, blank=True, default="", db_index=True)
    module_node = models.ForeignKey("projects.ProductModule",null=True,blank=True,on_delete=models.SET_NULL,related_name="case_assets")
    maintainer = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="maintained_cases")
    iteration = models.ForeignKey("projects.Iteration", null=True, blank=True, on_delete=models.SET_NULL)
    current_version = models.PositiveIntegerField(default=1)
    status = models.CharField(max_length=20, choices=[("draft","草稿"),("active","启用"),("needs_review","待复核-受需求变更影响"),("disabled","停用")], default="draft")
    priority = models.CharField(max_length=4, choices=[("P0","P0"),("P1","P1"),("P2","P2"),("P3","P3")], default="P2")
    origin = models.CharField(max_length=16, default="manual")  # manual/discovery/rule/llm
    tags = models.JSONField(default=list, blank=True)
    class Meta:
        unique_together = ("project", "code")

class TestCaseVersion(models.Model):
    objects = VisibleProjectManager('testcase__project')
    all_objects = models.Manager()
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
    objects = VisibleProjectManager('project')
    all_objects = models.Manager()
    project = models.ForeignKey("projects.Project", on_delete=models.CASCADE, related_name="testdata_batches")
    kind = models.CharField(max_length=30)  # user / order / product / address
    run_id = models.CharField(max_length=64, db_index=True)
    count = models.PositiveIntegerField()
    records = models.JSONField(default=list)
    created_by = models.ForeignKey("auth.User", null=True, on_delete=models.SET_NULL)


class CoverageJob(TimeStampedModel):
    """需求覆盖补齐任务：把「未覆盖需求」批量生成用例（规则快补 / AI 深化）。"""
    objects = VisibleProjectManager('project')
    all_objects = models.Manager()
    STATUS = [("running", "运行中"), ("done", "已完成"), ("failed", "失败"), ("cancelled", "已取消")]
    MODE = [("rule", "规则补齐"), ("llm", "AI 深化")]
    project = models.ForeignKey("projects.Project", on_delete=models.CASCADE, related_name="coverage_jobs")
    mode = models.CharField(max_length=10, choices=MODE, default="rule")
    per_requirement = models.PositiveIntegerField(default=1)   # 每个需求生成几条（规则模式）
    ai_limit = models.PositiveIntegerField(default=0)          # AI 模式最多深化多少条需求
    only_uncovered = models.BooleanField(default=True)
    target = models.CharField(max_length=12, default="uncovered")  # uncovered / thin / all
    status = models.CharField(max_length=12, choices=STATUS, default="running")
    total = models.PositiveIntegerField(default=0)
    processed = models.PositiveIntegerField(default=0)
    created_cases = models.PositiveIntegerField(default=0)
    error = models.TextField(blank=True, default="")
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)
    finished_at = models.DateTimeField(null=True, blank=True)


class CaseReview(TimeStampedModel):
    """用例评审记录：AI 生成/人工修改后的接受、退回、待复核，用于反哺质量。"""
    objects = VisibleProjectManager('case__project')
    all_objects = models.Manager()
    case = models.ForeignKey(TestCase, on_delete=models.CASCADE, related_name="reviews")
    action = models.CharField(max_length=12)  # approve / reject / needs_review
    note = models.CharField(max_length=500, blank=True, default="")
    reviewer = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)


class ExploratoryRun(TimeStampedModel):
    """探索式测试运行：参数变异/边界/pairwise 场景的真实执行记录。"""
    objects = VisibleProjectManager('project')
    all_objects = models.Manager()
    project = models.ForeignKey("projects.Project", on_delete=models.CASCADE, related_name="exploratory_runs")
    base_url = models.CharField(max_length=500)
    strategy = models.CharField(max_length=20, default="mixed")  # boundary / pairwise / missing / mixed
    target = models.CharField(max_length=300, blank=True, default="")
    status = models.CharField(max_length=20, default="finished")
    scenario_count = models.PositiveIntegerField(default=0)
    summary = models.JSONField(default=dict, blank=True)
    results = models.JSONField(default=list, blank=True)
    created_by = models.ForeignKey("auth.User", null=True, blank=True, on_delete=models.SET_NULL)

    class Meta:
        ordering = ["-id"]
