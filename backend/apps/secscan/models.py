from django.conf import settings
from django.db import models
from apps.core.project_visibility import VisibleProjectManager
from apps.core.models import TimeStampedModel


class SecurityRun(TimeStampedModel):
    """一次安全扫描运行：引擎 = zap（DAST 基线）/ semgrep（SAST）/ osv（SCA 依赖漏洞）/ gitleaks（密钥泄露）。
    findings 为归一化发现列表，每条带 fingerprint；与历史运行比对得出的「新增高危」才自动建缺陷，
    避免同一批已知问题反复建单（真正的成本在分诊，不在扫描）。"""
    objects = VisibleProjectManager('project')
    all_objects = models.Manager()
    ENGINE = [("zap", "ZAP 基线（DAST）"), ("semgrep", "Semgrep（SAST）"),
              ("osv", "OSV-Scanner（依赖漏洞）"), ("gitleaks", "Gitleaks（密钥泄露）"),
              ("nuclei", "Nuclei（受控模板）")]
    STATUS = [("running", "执行中"), ("completed", "完成"), ("skipped", "已跳过"), ("error", "执行错误")]
    project = models.ForeignKey("projects.Project", on_delete=models.CASCADE, related_name="security_runs")
    engine = models.CharField(max_length=20, choices=ENGINE)
    target = models.CharField(max_length=600)  # zap 为 URL；源码三件套为服务器本地目录
    status = models.CharField(max_length=20, choices=STATUS, default="running")
    findings = models.JSONField(default=list)
    new_finding_keys = models.JSONField(default=list)  # 本次相对历史新增的 fingerprint
    defect_codes = models.JSONField(default=list)  # 本次为新增高危自动建的缺陷编号
    note = models.TextField(blank=True)
    ai_summary = models.TextField(blank=True)  # AI 对整批发现的中文研判（人工触发，标注模型生成）
    ai_model = models.CharField(max_length=120, blank=True)
    ai_analyzed_at = models.DateTimeField(null=True, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)

    class Meta:
        ordering = ["-created_at"]


class SecBaseline(TimeStampedModel):
    """静态/安全基线（静态域 B）：把某引擎当前全部发现指纹冻结为「已接受基线」。
    之后运行的发现若命中基线，不再算新增、不自动建单；基线之外的才走新增治理。
    基线是显式的人工接受动作（谁在何时接受了哪些问题），与历史比对并存。"""
    objects = VisibleProjectManager('project')
    all_objects = models.Manager()
    project = models.ForeignKey("projects.Project", on_delete=models.CASCADE, related_name="security_baselines")
    engine = models.CharField(max_length=20)
    keys = models.JSONField(default=list)
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)

    class Meta:
        unique_together = ("project", "engine")
