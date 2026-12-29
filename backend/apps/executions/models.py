from django.db import models
from apps.core.project_visibility import VisibleProjectManager
from apps.core.models import TimeStampedModel

class TestPlan(TimeStampedModel):
    objects = VisibleProjectManager('project')
    all_objects = models.Manager()
    project = models.ForeignKey("projects.Project", on_delete=models.CASCADE, related_name="test_plans")
    name = models.CharField(max_length=200)
    iteration = models.ForeignKey("projects.Iteration", null=True, blank=True, on_delete=models.SET_NULL)
    snapshot = models.JSONField(default=dict)  # 冻结用例版本+代码版本
    schedule_enabled = models.BooleanField(default=False)
    schedule_type = models.CharField(max_length=20, default="daily")  # daily / interval
    schedule_time = models.CharField(max_length=5, default="02:00")
    interval_hours = models.PositiveIntegerField(default=24)
    schedule_base_url = models.CharField(max_length=500, blank=True)
    last_run_at = models.DateTimeField(null=True, blank=True)
    next_run_at = models.DateTimeField(null=True, blank=True)

class SchedulerHeartbeat(TimeStampedModel):
    """调度器心跳（单例行，id=1）：run_due_plans 管理命令每次循环跑完后更新。
    页面据此判断调度进程是否在跑——没跑时不再只显示 next_run_at。"""
    last_check_at = models.DateTimeField(null=True, blank=True)
    last_run_count = models.PositiveIntegerField(default=0)
    missed_run_count = models.PositiveIntegerField(default=0)
    last_error = models.TextField(blank=True)

class ExecutionRun(TimeStampedModel):
    objects = VisibleProjectManager('plan__project')
    all_objects = models.Manager()
    plan = models.ForeignKey(TestPlan, on_delete=models.CASCADE, related_name="runs")
    status = models.CharField(max_length=20, default="queued")
    environment = models.CharField(max_length=100, default="test")

class ExecutionResult(models.Model):
    objects = VisibleProjectManager('run__plan__project', 'testcase__project')
    all_objects = models.Manager()
    run = models.ForeignKey(ExecutionRun, on_delete=models.CASCADE, related_name="results")
    testcase = models.ForeignKey("testcases.TestCase", on_delete=models.CASCADE)
    testcase_version = models.PositiveIntegerField()
    code_version = models.PositiveIntegerField(null=True, blank=True)
    requirement_refs = models.JSONField(default=list)  # 执行快照：当时关联的需求及版本
    status = models.CharField(max_length=20)  # passed/failed/error/skipped
    evidence = models.JSONField(default=dict)  # 日志/截图/响应引用
    created_at = models.DateTimeField(auto_now_add=True)
    attribution = models.JSONField(default=dict, blank=True)  # 失败归因（environment/product/data/contract/flaky）



class SchedulerLock(TimeStampedModel):
    """调度器分布式锁：DB 行锁 + 过期时间，防止多实例重复跑计划。"""
    name = models.CharField(max_length=50, unique=True)
    holder = models.CharField(max_length=120, blank=True, default="")
    expires_at = models.DateTimeField(null=True, blank=True)


class TestLevelRun(TimeStampedModel):
    """单元/集成级测试结果：平台不自执行这两级，只导入外部产出的 JUnit 报告并统计。"""
    objects = VisibleProjectManager('project')
    all_objects = models.Manager()
    LEVELS = [
        ("unit", "单元"),
        ("integration", "集成"),
        ("system", "系统"),
        ("acceptance", "验收"),
        ("maintainability", "可维护性"),
        ("portability", "可移植性"),
    ]
    project = models.ForeignKey("projects.Project", on_delete=models.CASCADE, related_name="test_level_runs")
    level = models.CharField(max_length=20, choices=LEVELS)
    source = models.CharField(max_length=20, default="junit")
    total = models.PositiveIntegerField(default=0)
    passed = models.PositiveIntegerField(default=0)
    failed = models.PositiveIntegerField(default=0)
    skipped = models.PositiveIntegerField(default=0)
    duration_ms = models.PositiveIntegerField(default=0)
    report = models.JSONField(default=dict, blank=True)  # 套件/失败明细/用例状态（有上限）
    created_by = models.ForeignKey("auth.User", null=True, blank=True, on_delete=models.SET_NULL)


class AppiumDevice(TimeStampedModel):
    """Appium 设备池里的一台设备（一个 Appium Server 上的一台真机/模拟器）。

    project 为空 = 全局设备（所有项目可租）；不为空 = 项目私有设备。
    租约：status=busy 时 lease_until 到期即视为可被重新租用（进程崩溃也不会永久占死）。
    """
    objects = VisibleProjectManager('project')
    all_objects = models.Manager()
    STATUS = [("idle", "空闲"), ("busy", "占用"), ("offline", "离线")]
    project = models.ForeignKey("projects.Project", null=True, blank=True, on_delete=models.CASCADE,
                                related_name="appium_devices")
    name = models.CharField(max_length=120)
    appium_url = models.CharField(max_length=500)
    platform = models.CharField(max_length=40)  # android / ios / windows / macos
    capabilities = models.JSONField(default=dict, blank=True)
    status = models.CharField(max_length=20, choices=STATUS, default="idle")
    lease_until = models.DateTimeField(null=True, blank=True)
    last_seen = models.DateTimeField(null=True, blank=True)
    created_by = models.ForeignKey("auth.User", null=True, blank=True, on_delete=models.SET_NULL)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["appium_url", "name"],
                                               name="uniq_appium_device_url_name")]
        indexes = [models.Index(fields=["project", "platform", "status"],
                                name="idx_appium_device_pool")]

    def __str__(self) -> str:
        return f"{self.name}@{self.appium_url}({self.status})"
