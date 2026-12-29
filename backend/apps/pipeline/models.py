from django.conf import settings
from django.db import models
from apps.core.project_visibility import VisibleProjectManager
from apps.core.models import TimeStampedModel


class PipelineRun(TimeStampedModel):
    """一键全流程运行：按固定八阶段顺序串起 环境→用例→代码→执行→Fuzz→安全→性能→故障，
    每阶段结果汇总进 summary，终局由规则给出 verdict（pass/conditional/fail）并生成主管简报。"""
    objects = VisibleProjectManager('project')
    all_objects = models.Manager()
    STATUS = [("running", "执行中"), ("done", "已完成"), ("failed", "执行失败"), ("cancelled", "已取消")]
    VERDICT = [("pass", "通过"), ("conditional", "有条件通过"), ("fail", "不通过")]
    project = models.ForeignKey("projects.Project", on_delete=models.CASCADE, related_name="pipeline_runs")
    name = models.CharField(max_length=200, default="")
    status = models.CharField(max_length=20, choices=STATUS, default="running")
    config = models.JSONField(default=dict)        # 本轮开关与目标（base_url/code_dir/engines/...）
    stages = models.JSONField(default=list)        # [{key,name,status,summary,note,started_at,finished_at}]
    summary = models.JSONField(default=dict)       # 各阶段关键数字 + verdict_reasons + failed_stages
    verdict = models.CharField(max_length=20, choices=VERDICT, blank=True, default="")
    ai_brief = models.TextField(blank=True)        # AI 测试主管简报（与 SupervisorBrief 同步一份）
    ai_model = models.CharField(max_length=100, blank=True, default="")
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True,
                                   on_delete=models.SET_NULL, related_name="pipeline_runs")
    started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]


class SupervisorBrief(TimeStampedModel):
    """AI 测试主管简报：向老板汇报的四段式结论（结论/关键数据/主要风险/建议下一步）。
    source=pipeline 为全流程收尾自动生成，manual 为页面手动生成。"""
    objects = VisibleProjectManager('project')
    all_objects = models.Manager()
    SOURCE = [("pipeline", "全流程自动"), ("manual", "手动生成")]
    project = models.ForeignKey("projects.Project", on_delete=models.CASCADE, related_name="supervisor_briefs")
    pipeline_run = models.ForeignKey(PipelineRun, null=True, blank=True,
                                     on_delete=models.SET_NULL, related_name="briefs")
    content = models.TextField()
    model = models.CharField(max_length=100, blank=True, default="")
    source = models.CharField(max_length=20, choices=SOURCE, default="manual")
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True,
                                   on_delete=models.SET_NULL, related_name="supervisor_briefs")

    class Meta:
        ordering = ["-created_at"]
