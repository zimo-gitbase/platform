from django.db import models
from apps.core.project_visibility import VisibleProjectManager
from django.conf import settings
from apps.core.models import TimeStampedModel
from apps.core.fields import EncryptedTextField

class Project(TimeStampedModel):
    objects = VisibleProjectManager('')
    all_objects = models.Manager()
    name = models.CharField(max_length=200)
    key = models.CharField(max_length=32)  # 如 PLAT
    active_key = models.CharField(max_length=32, null=True, blank=True, unique=True, editable=False)
    deleted_at = models.DateTimeField(null=True, blank=True, db_index=True)
    deleted_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True,
                                   on_delete=models.SET_NULL, related_name="archived_projects")
    description = models.TextField(blank=True)
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="owned_projects")
    allowed_hosts = models.JSONField(default=list, blank=True)  # 安全扫描白名单域名，空=仅允许本机/内网测试地址
    db_url = EncryptedTextField(max_length=800, blank=True, default="")  # 被测库 DSN（加密落库；执行数据断言用，只读）
    gate_enabled = models.BooleanField(default=False)          # 定时门禁
    gate_interval_hours = models.PositiveIntegerField(default=24)
    gate_min_coverage = models.FloatField(default=0.8)
    last_gate_at = models.DateTimeField(null=True, blank=True)

    def save(self, *args, **kwargs):
        self.active_key = None if self.deleted_at else self.key
        fields = kwargs.get("update_fields")
        if fields is not None and ("key" in fields or "deleted_at" in fields):
            kwargs["update_fields"] = set(fields) | {"active_key"}
        return super().save(*args, **kwargs)

    class Meta:
        constraints = [
            models.CheckConstraint(
                check=(models.Q(deleted_at__isnull=True, active_key__isnull=False, active_key=models.F("key")) |
                       models.Q(deleted_at__isnull=False, active_key__isnull=True)),
                name="project_active_key_matches_visibility",
            ),
        ]

class ProductModule(TimeStampedModel):
    """One project-level, page-oriented directory shared by all test assets."""
    objects = VisibleProjectManager('project')
    all_objects = models.Manager()
    project = models.ForeignKey(Project, on_delete=models.CASCADE, related_name="product_modules")
    parent = models.ForeignKey("self", null=True, blank=True, on_delete=models.RESTRICT, related_name="children")
    name = models.CharField(max_length=80)
    stable_key = models.CharField(max_length=100)
    kind = models.CharField(max_length=12, choices=[("page","业务页面"),("technical","技术模块"),("pending","待确认"),("manual","人工模块")], default="manual")
    path = models.CharField(max_length=120, db_index=True)
    evidence = models.JSONField(default=dict, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["project","stable_key"],name="product_module_key_unique"),
            models.UniqueConstraint(fields=["project","path"],name="product_module_path_unique"),
        ]


class Iteration(TimeStampedModel):
    """迭代/版本：需求、用例、BUG、代码版本共同挂靠的迭代维度。"""
    objects = VisibleProjectManager('project')
    all_objects = models.Manager()
    project = models.ForeignKey(Project, on_delete=models.CASCADE, related_name="iterations")
    name = models.CharField(max_length=100)  # 如 Sprint 12 / v1.3.0
    status = models.CharField(max_length=20, choices=[("planning","规划中"),("active","进行中"),("released","已发布"),("closed","已关闭")], default="planning")
    start_date = models.DateField(null=True, blank=True)
    end_date = models.DateField(null=True, blank=True)

class Baseline(TimeStampedModel):
    """迭代基线：冻结一组版本号，执行与报告以此为准。"""
    objects = VisibleProjectManager('iteration__project')
    all_objects = models.Manager()
    iteration = models.OneToOneField(Iteration, on_delete=models.CASCADE, related_name="baseline")
    snapshot = models.JSONField(default=dict)  # {requirement_id: version_no, testcase_id: version_no, code_id: version_no}

class ProjectMember(models.Model):
    objects = VisibleProjectManager('project')
    all_objects = models.Manager()
    ROLE_CHOICES = [("owner","Owner"),("admin","管理员"),("tester","测试"),("developer","开发"),("viewer","只读")]
    project = models.ForeignKey(Project, on_delete=models.CASCADE, related_name="members")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="project_memberships")
    role = models.CharField(max_length=20, choices=ROLE_CHOICES)
    class Meta:
        unique_together = ("project", "user")


class DiscoveredApi(TimeStampedModel):
    """接口自动发现结果：来自 OpenAPI 导入或源码路由解析。"""
    objects = VisibleProjectManager('project')
    all_objects = models.Manager()
    project = models.ForeignKey(Project, on_delete=models.CASCADE, related_name="discovered_apis")
    method = models.CharField(max_length=10)
    path = models.CharField(max_length=500)
    summary = models.CharField(max_length=300, blank=True)
    response_fields = models.JSONField(default=dict, blank=True)  # OpenAPI 成功响应字段 {名: 类型}，供结构断言与契约 diff
    request_params = models.JSONField(default=dict, blank=True)
    framework = models.CharField(max_length=40, blank=True, default="")
    language = models.CharField(max_length=20, blank=True, default="")
    location = models.CharField(max_length=300, blank=True, default="")  # 必填请求参数 {parameters:[{name,in,type,example}], body:{required:[...], properties:{字段:占位值}}, body_required:bool}，供生成用例带参调用
    source = models.CharField(max_length=20, choices=[("openapi", "OpenAPI"), ("source", "源码解析"), ("runtime", "运行时抓包"), ("manual", "手工")], default="openapi")
    fingerprint = models.CharField(max_length=64)
    class Meta:
        unique_together = ("project", "fingerprint")


class ApiSpecSnapshot(TimeStampedModel):
    """轻量契约层：每次导入 OpenAPI 时把接口+响应字段存一份版本快照，
    与上一版 diff 出破坏性变更（删接口/删字段/改类型），供影响分析。
    不做 Pact 式消费方契约（单 Owner 场景采用税不成立，见接口调研）。"""
    objects = VisibleProjectManager('project')
    all_objects = models.Manager()
    project = models.ForeignKey(Project, on_delete=models.CASCADE, related_name="spec_snapshots")
    version_no = models.PositiveIntegerField()
    spec_hash = models.CharField(max_length=64)
    endpoints = models.JSONField(default=list)  # [{method, path, response_fields:{名:类型}}]
    raw_spec = models.TextField(blank=True, default="")  # 原始 OpenAPI 文本（供 Schemathesis 等按原文 fuzz；旧快照为空）
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)
    class Meta:
        unique_together = ("project", "version_no")


class ApiFuzzRun(TimeStampedModel):
    """接口属性化 Fuzz 运行（接口域 B）：用最近一份契约快照驱动 Schemathesis
    对真实服务做属性化测试（自动生成边界/异常输入，校验状态码与响应结构）。
    只对白名单目标；失败里只有 5xx 崩溃类自动建缺陷，其余作为报告项分诊。"""
    objects = VisibleProjectManager('project')
    all_objects = models.Manager()
    STATUS = [("running", "执行中"), ("passed", "通过"), ("failed", "有失败"),
              ("skipped", "已跳过"), ("error", "执行错误"), ("cancelling", "正在终止"), ("cancelled", "已取消")]
    project = models.ForeignKey(Project, on_delete=models.CASCADE, related_name="api_fuzz_runs")
    spec_version = models.PositiveIntegerField(default=0)
    base_url = models.CharField(max_length=600)
    max_examples = models.PositiveIntegerField(default=30)
    status = models.CharField(max_length=20, choices=STATUS, default="running")
    worker_heartbeat = models.DateTimeField(null=True, blank=True)  # only while a child process is supervised
    failures = models.JSONField(default=list)   # [{endpoint, check, message}]
    summary = models.JSONField(default=dict)    # {tests, failures}
    note = models.TextField(blank=True)
    defect_codes = models.JSONField(default=list)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)

    class Meta:
        ordering = ["-created_at"]


class EnvRecipe(TimeStampedModel):
    """临时环境配方（系统域 S1）：一份 docker-compose 描述一个可一键拉起/销毁的
    临时被测环境（如 被测系统 + 数据库 + Toxiproxy 网关）。compose 以项目命名空间
    隔离（platform-recipe-<id>），销毁默认保留数据卷以免误删。与 Testcontainers 的
    关系：配方是声明式整环境，适合计划级回归；单测级容器仍走代码内 Testcontainers。"""
    objects = VisibleProjectManager('project')
    all_objects = models.Manager()
    STATUS = [("idle", "未启动"), ("running", "运行中"), ("error", "出错"), ("unavailable", "环境不可用")]
    project = models.ForeignKey(Project, on_delete=models.CASCADE, related_name="env_recipes")
    name = models.CharField(max_length=120)
    compose_yaml = models.TextField()
    services = models.JSONField(default=list)   # 解析出的服务名清单
    status = models.CharField(max_length=20, choices=STATUS, default="idle")
    last_note = models.TextField(blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)

    class Meta:
        ordering = ["-created_at"]


class ProjectKnowledge(TimeStampedModel):
    """项目世界模型快照：需求/接口/数据模型/代码地图/元素/历史，供 AI 与生成器检索。"""
    objects = VisibleProjectManager('project')
    all_objects = models.Manager()
    STATUS = [("ready", "可用"), ("failed", "失败")]
    project = models.ForeignKey(Project, on_delete=models.CASCADE, related_name="knowledge_snapshots")
    version = models.PositiveIntegerField(default=1)
    status = models.CharField(max_length=10, choices=STATUS, default="ready")
    stats = models.JSONField(default=dict, blank=True)
    sections = models.JSONField(default=dict, blank=True)
    sources = models.JSONField(default=dict, blank=True)   # code_path/db_path/耗时等
    error = models.TextField(blank=True, default="")
    built_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)

    class Meta:
        ordering = ["-version"]


class BusinessFlow(TimeStampedModel):
    """业务流/状态机模型：由实体关系 + 需求状态语义 + 接口推导，可 AI 深化。"""
    objects = VisibleProjectManager('project')
    all_objects = models.Manager()
    project = models.ForeignKey(Project, on_delete=models.CASCADE, related_name="business_flows")
    source = models.CharField(max_length=10, default="rule")  # rule / llm
    flows = models.JSONField(default=list)
    model = models.CharField(max_length=100, blank=True, default="")


class ReleaseDecision(TimeStampedModel):
    """发布判断快照：结论 + 理由 + 证据，用于回查“当时为什么放/不放”。"""
    objects = VisibleProjectManager('project')
    all_objects = models.Manager()
    project = models.ForeignKey(Project, on_delete=models.CASCADE, related_name="release_decisions")
    verdict = models.CharField(max_length=10)  # go / review / block
    reasons = models.JSONField(default=list)
    evidence = models.JSONField(default=list)
    summary = models.TextField(blank=True, default="")
    source = models.CharField(max_length=10, default="rule")


class BenchmarkRun(TimeStampedModel):
    """度量基准的一次运行快照（归因准确率 / 历史 BUG 复现）。

    只存度量结果，不冒充真实结论：
    - kind=attribution：correct/false_positive/false_negative 按混淆矩阵口径，
      metric 里带 accuracy、false_positive_rate、false_negative_rate、confusion 明细；
    - kind=reproduction：total=步骤数，correct=满足预期的步骤数，false_negative=失败步骤数。
    """
    objects = VisibleProjectManager('project')
    all_objects = models.Manager()
    KINDS = [("attribution", "归因准确率"), ("reproduction", "历史 BUG 复现")]
    project = models.ForeignKey(Project, on_delete=models.CASCADE, related_name="benchmark_runs")
    kind = models.CharField(max_length=20, choices=KINDS, default="attribution")
    total = models.PositiveIntegerField(default=0)
    correct = models.PositiveIntegerField(default=0)
    false_positive = models.PositiveIntegerField(default=0)
    false_negative = models.PositiveIntegerField(default=0)
    metric = models.JSONField(default=dict, blank=True)   # 指标明细（口径见 metric["definition"]）
    notes = models.TextField(blank=True, default="")
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True,
                                   on_delete=models.SET_NULL, related_name="benchmark_runs")

    class Meta:
        ordering = ["-created_at"]


class ReproductionCase(TimeStampedModel):
    """历史 BUG 复现用例：把已修 BUG 的复现步骤固化成可重跑的 HTTP 步骤序列。

    只做度量，不建新缺陷：跑失败说明该 BUG 仍可复现，记 failed 供人判断。
    steps: [{method, path, body, expect_status, expect_json_path}]
    """
    objects = VisibleProjectManager('project')
    all_objects = models.Manager()
    STATUS = [("draft", "草稿"), ("passed", "通过"), ("failed", "失败")]
    project = models.ForeignKey(Project, on_delete=models.CASCADE, related_name="reproduction_cases")
    defect = models.ForeignKey("defects.Defect", null=True, blank=True,
                               on_delete=models.SET_NULL, related_name="reproduction_cases")
    name = models.CharField(max_length=200)
    steps = models.JSONField(default=list, blank=True)
    base_url = models.CharField(max_length=600, blank=True, default="")
    status = models.CharField(max_length=10, choices=STATUS, default="draft")
    last_result = models.JSONField(default=dict, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True,
                                   on_delete=models.SET_NULL, related_name="reproduction_cases")

    class Meta:
        ordering = ["-created_at"]


class TaskCheck(TimeStampedModel):
    """任务/队列断言：定时检查“该消费的消费了、该跑的跑了”。

    kind:
    - sql_absent：SQL 查出“不该存在的行”（积压任务/超时心跳），0 行=通过
    - redis_len：Redis 列表长度不超过阈值（无依赖，原生 RESP）
    - 协议类：graphql_query（GraphQL 查询）/ ws_check（WebSocket 消息）/ kafka_lag（消费组积压）
    - package_verify：安装包存在/大小/sha256/代码签名（仅 macOS，非 darwin 明确标注不支持）
    """
    objects = VisibleProjectManager('project')
    all_objects = models.Manager()
    KIND = [("sql_absent", "SQL 不应存在行"), ("redis_len", "Redis 队列长度"),
            ("grpc_health", "gRPC 健康检查"), ("rabbit_depth", "RabbitMQ 队列深度"),
            ("kafka_topics", "Kafka 主题/连通性"), ("sqs_depth", "SQS 队列深度"),
            ("celery_queue", "Celery 队列积压"), ("graphql_query", "GraphQL 查询"),
            ("ws_check", "WebSocket 消息断言"), ("kafka_lag", "Kafka 消费组积压"),
            ("i18n_locale", "本地化键一致性"), ("package_verify", "安装包校验")]
    project = models.ForeignKey(Project, on_delete=models.CASCADE, related_name="task_checks")
    name = models.CharField(max_length=120)
    kind = models.CharField(max_length=20, choices=KIND, default="sql_absent")
    config = models.JSONField(default=dict)
    enabled = models.BooleanField(default=True)
    interval_minutes = models.PositiveIntegerField(default=15)
    last_run_at = models.DateTimeField(null=True, blank=True)
    last_status = models.CharField(max_length=10, blank=True, default="")  # pass/fail/error
    last_result = models.JSONField(default=dict, blank=True)
