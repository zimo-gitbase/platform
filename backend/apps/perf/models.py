from django.conf import settings
from django.db import models
from apps.core.project_visibility import VisibleProjectManager
from apps.core.models import TimeStampedModel


class PerfRun(TimeStampedModel):
    """一次性能检查：k6 协议级压测或 Lighthouse 前端预算，判定靠阈值，超标自动建性能缺陷。"""
    objects = VisibleProjectManager('project')
    all_objects = models.Manager()
    KIND = [("k6", "k6 接口压测"), ("lighthouse", "Lighthouse 前端预算")]
    STATUS = [("running", "执行中"), ("passed", "达标"), ("failed", "未达标"),
              ("skipped", "已跳过"), ("error", "执行错误")]
    project = models.ForeignKey("projects.Project", on_delete=models.CASCADE, related_name="perf_runs")
    kind = models.CharField(max_length=20, choices=KIND)
    target_url = models.CharField(max_length=600)
    config = models.JSONField(default=dict)
    status = models.CharField(max_length=20, choices=STATUS, default="running")
    metrics = models.JSONField(default=dict)
    breaches = models.JSONField(default=list)
    note = models.TextField(blank=True)
    defect = models.ForeignKey("defects.Defect", null=True, blank=True,
                               on_delete=models.SET_NULL, related_name="perf_runs")
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)

    class Meta:
        ordering = ["-created_at"]
