from django.db import models
from apps.core.project_visibility import VisibleProjectManager
from django.conf import settings
from apps.core.models import TimeStampedModel

class Defect(TimeStampedModel):
    """BUG 本体。提交外部缺陷系统按决策免审批，提交即同步并回写 external_id。"""
    objects = VisibleProjectManager('project')
    all_objects = models.Manager()
    project = models.ForeignKey("projects.Project", on_delete=models.CASCADE, related_name="defects")
    code = models.CharField(max_length=32)  # BUG-301
    title = models.CharField(max_length=300)
    module = models.CharField(max_length=120, blank=True, default="", db_index=True)
    module_node = models.ForeignKey("projects.ProductModule",null=True,blank=True,on_delete=models.SET_NULL,related_name="defect_assets")
    severity = models.CharField(max_length=20, default="major")
    # 缺陷来源结构化：execution/fuzz/exploratory/security/perf/taskcheck/manual
    source = models.CharField(max_length=20, default="manual")
    status = models.CharField(max_length=20, choices=[("new","新建"),("assigned","已指派"),("fixing","修复中"),("fixed","已修复"),("verified","已验证"),("closed","已关闭"),("reopened","重新打开")], default="new")
    reporter = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="reported_defects")
    assignee = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="assigned_defects")
    iteration_found = models.ForeignKey("projects.Iteration", null=True, blank=True, on_delete=models.SET_NULL, related_name="defects_found")
    iteration_fixed = models.ForeignKey("projects.Iteration", null=True, blank=True, on_delete=models.SET_NULL, related_name="defects_fixed")
    current_version = models.PositiveIntegerField(default=1)
    external_system = models.CharField(max_length=50, blank=True)  # 来自 {{bug_system_api}} 配置
    external_id = models.CharField(max_length=100, blank=True)
    # 修复建议缓存：刷新接口（大模型）写入；详情默认读规则版，不阻塞在 LLM 上
    fix_suggestion = models.JSONField(null=True, default=None)
    fix_suggestion_at = models.DateTimeField(null=True, blank=True, default=None)
    ai_triage = models.JSONField(default=dict, blank=True)  # AI 分诊：定级/根因/影响/复现/补丁建议
    ai_triage_at = models.DateTimeField(null=True, blank=True, default=None)
    class Meta:
        unique_together = ("project", "code")

class DefectVersion(models.Model):
    objects = VisibleProjectManager('defect__project')
    all_objects = models.Manager()
    defect = models.ForeignKey(Defect, on_delete=models.CASCADE, related_name="versions")
    version_no = models.PositiveIntegerField()
    description = models.TextField()
    reproduce_steps = models.JSONField(default=list)
    status_snapshot = models.CharField(max_length=20)
    change_note = models.CharField(max_length=500, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)
    created_at = models.DateTimeField(auto_now_add=True)
    class Meta:
        unique_together = ("defect", "version_no")

class AssignmentHistory(models.Model):
    objects = VisibleProjectManager('defect__project')
    all_objects = models.Manager()
    defect = models.ForeignKey(Defect, on_delete=models.CASCADE, related_name="assignment_history")
    from_user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    to_user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    changed_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)
    created_at = models.DateTimeField(auto_now_add=True)
