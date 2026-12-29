from django.conf import settings
from django.db import models
from apps.core.project_visibility import VisibleProjectManager
from apps.core.models import TimeStampedModel


class ChaosRun(TimeStampedModel):
    """一次故障演练（Principles of Chaos 四步：稳态假设→注入故障→观测→清理恢复）。
    故障只经 Toxiproxy 代理注入到白名单/内网目标，演练结束必删代理与 toxic（finally 清理）。"""
    objects = VisibleProjectManager('project')
    all_objects = models.Manager()
    TOXIC = [("latency", "延迟注入"), ("bandwidth", "带宽限制"), ("timeout", "超时断连"),
             ("slicer", "分片延迟")]
    STATUS = [("running", "执行中"), ("passed", "符合预期"), ("failed", "不符合预期"),
              ("skipped", "已跳过"), ("error", "执行错误")]
    project = models.ForeignKey("projects.Project", on_delete=models.CASCADE, related_name="chaos_runs")
    name = models.CharField(max_length=200)
    target_url = models.CharField(max_length=600)      # 上游（被注入故障的服务地址）
    toxic_type = models.CharField(max_length=20, choices=TOXIC)
    params = models.JSONField(default=dict)            # latency_ms / rate_kbps / timeout_ms / slicer 面参数
    expectation = models.JSONField(default=dict)       # {mode: completes|max_ms|fails, max_ms}
    status = models.CharField(max_length=20, choices=STATUS, default="running")
    observed = models.JSONField(default=dict)          # {baseline_ms, fault_ms, fault_status, cleaned}
    note = models.TextField(blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)

    class Meta:
        ordering = ["-created_at"]
