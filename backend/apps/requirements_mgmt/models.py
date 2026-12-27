from django.db import models
from django.conf import settings
from apps.core.models import TimeStampedModel
from apps.core.fields import EncryptedTextField

class RequirementDocument(TimeStampedModel):
    """需求文档：兼容暂无需求——可后导入 Word/Markdown/PDF/Excel 再拆分。"""
    project = models.ForeignKey("projects.Project", on_delete=models.CASCADE, related_name="req_documents")
    title = models.CharField(max_length=300)
    content = models.TextField(blank=True)  # 规格书全文（Markdown），按模块分节
    file_ref = models.CharField(max_length=500, blank=True)  # MinIO 对象引用，不存文件本体
    version_label = models.CharField(max_length=50, default="v1")

class Requirement(TimeStampedModel):
    project = models.ForeignKey("projects.Project", on_delete=models.CASCADE, related_name="requirements")
    code = models.CharField(max_length=32)  # REQ-102，项目内唯一
    title = models.CharField(max_length=300)
    module = models.CharField(max_length=120, blank=True, default="", db_index=True)
    origin_key = models.CharField(max_length=160, blank=True, default="", db_index=True)
    confidence = models.CharField(
        max_length=10,
        choices=[("high", "高"), ("medium", "中"), ("low", "低"), ("", "未评级")],
        blank=True,
        default="",
    )
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="owned_requirements")
    iteration = models.ForeignKey("projects.Iteration", null=True, blank=True, on_delete=models.SET_NULL)
    current_version = models.PositiveIntegerField(default=1)
    status = models.CharField(max_length=20, default="active")
    class Meta:
        unique_together = ("project", "code")

class RequirementVersion(models.Model):
    """不可变历史版本：内容、验收标准、变更说明、diff 摘要。"""
    SOURCE_CHOICES = [
        ("import", "导入拆分"),
        ("llm_import", "AI导入拆分"),
        ("mined", "双源逆向挖掘"),
        ("manual", "手工"),
        ("edit", "编辑"),
        ("restore", "恢复"),
    ]
    requirement = models.ForeignKey(Requirement, on_delete=models.CASCADE, related_name="versions")
    version_no = models.PositiveIntegerField()
    content = models.TextField()
    acceptance_criteria = models.TextField(blank=True)
    change_note = models.CharField(max_length=500, blank=True)
    source = models.CharField(max_length=20, choices=SOURCE_CHOICES, default="manual")
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)
    created_at = models.DateTimeField(auto_now_add=True)
    class Meta:
        unique_together = ("requirement", "version_no")
        ordering = ["version_no"]


class RequirementEvidence(models.Model):
    """需求证据链：支持源码 AST / 测试 / Git / 运行时 UI 状态 / 运行时 API / OpenAPI 等多源证据。"""
    SOURCE_TYPE_CHOICES = [
        ("code_ast", "代码静态分析"),
        ("code_test", "测试断言"),
        ("git_commit", "Git历史"),
        ("runtime_state", "运行时UI状态"),
        ("runtime_api", "运行时API抓包"),
        ("openapi", "OpenAPI契约"),
        ("doc_config", "配置与Schema"),
        ("legacy_blackbox", "黑盒资产"),
        ("review_record", "复核观察记录"),
    ]
    requirement_version = models.ForeignKey(RequirementVersion, on_delete=models.CASCADE, related_name="evidences")
    source_type = models.CharField(max_length=24, choices=SOURCE_TYPE_CHOICES, default="code_ast")
    repo_role = models.CharField(max_length=20, blank=True, default="")
    source_ref = models.CharField(max_length=500, blank=True, default="")
    file_path = models.CharField(max_length=500, help_text="文件路径或运行时标识")
    line_number = models.PositiveIntegerField(null=True, blank=True, help_text="行号（可选，None 表示整个文件或运行时证据）")
    snippet = models.TextField(blank=True, help_text="代码片段或抓包摘要，便于前端展示")
    confidence = models.CharField(
        max_length=20,
        choices=[("high", "高"), ("medium", "中"), ("low", "低")],
        default="medium",
        help_text="置信度：high（确定）/ medium（推测）/ low（不确定）"
    )
    content_hash = models.CharField(
        max_length=64, blank=True, default="",
        help_text="证据指向代码内容的 sha256，用于漂移检测"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["file_path", "line_number"]
        verbose_name = "需求证据"
        verbose_name_plural = "需求证据"


class RequirementReviewIssue(models.Model):
    """复核问题：fresh-context reviewer 发现的问题。"""
    CATEGORY_CHOICES = [
        ("omission", "遗漏行为"),
        ("contradiction", "矛盾"),
        ("misclassification", "误分类"),
        ("ui_description", "UI描述冒充需求"),
        ("scenario_gap", "场景缺口"),
        ("no_evidence", "无证据"),
        ("untestable", "不可测试"),
    ]
    STATUS_CHOICES = [
        ("open", "待处理"),
        ("resolved", "已解决"),
        ("wontfix", "不修复"),
    ]

    requirement = models.ForeignKey(Requirement, on_delete=models.CASCADE, related_name="review_issues")
    category = models.CharField(max_length=20, choices=CATEGORY_CHOICES)
    description = models.TextField(help_text="问题说明")
    code_location = models.CharField(max_length=500, blank=True, help_text="相关代码位置 path:line")
    fix_suggestion = models.TextField(blank=True, help_text="修复建议")
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="open")
    created_at = models.DateTimeField(auto_now_add=True)
    resolved_at = models.DateTimeField(null=True, blank=True)
    resolved_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="resolved_review_issues")

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "需求复核问题"
        verbose_name_plural = "需求复核问题"


class CodebaseScanResult(TimeStampedModel):
    """代码库静态分析结果：路由、模型、服务、UI、配置、测试清单。"""
    SCAN_TYPE_CHOICES = [
        ("route", "路由"),
        ("model", "数据模型"),
        ("service", "服务层"),
        ("ui", "UI组件"),
        ("config", "配置"),
        ("test", "测试"),
    ]

    project = models.ForeignKey("projects.Project", on_delete=models.CASCADE, related_name="codebase_scans")
    scan_type = models.CharField(max_length=20, choices=SCAN_TYPE_CHOICES)
    inventory = models.JSONField(default=dict, help_text="扫描结果清单 {file: [item_name, ...]}")
    summary = models.TextField(blank=True, help_text="扫描结果摘要")
    scan_timestamp = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-scan_timestamp"]
        verbose_name = "代码库扫描结果"
        verbose_name_plural = "代码库扫描结果"


class RequirementDriftAlert(models.Model):
    """需求漂移告警：代码变更后需求证据失效，提示需求可能已过时。"""
    DRIFT_TYPE_CHOICES = [
        ("file_missing", "证据文件已删除"),
        ("content_changed", "证据代码已变更"),
        ("line_shifted", "行号已偏移"),
    ]
    STATUS_CHOICES = [
        ("open", "待处理"),
        ("acknowledged", "已确认"),
        ("dismissed", "已忽略"),
        ("resolved", "已修复"),
    ]

    requirement = models.ForeignKey(Requirement, on_delete=models.CASCADE, related_name="drift_alerts")
    evidence = models.ForeignKey(
        RequirementEvidence, null=True, blank=True, on_delete=models.SET_NULL,
        related_name="drift_alerts",
    )
    drift_type = models.CharField(max_length=20, choices=DRIFT_TYPE_CHOICES)
    description = models.TextField(help_text="漂移说明")
    file_path = models.CharField(max_length=500, blank=True)
    old_hash = models.CharField(max_length=64, blank=True)
    new_hash = models.CharField(max_length=64, blank=True)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="open")
    detected_at = models.DateTimeField(auto_now_add=True)
    resolved_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-detected_at"]
        verbose_name = "需求漂移告警"
        verbose_name_plural = "需求漂移告警"


class RequirementClarification(models.Model):
    """需求澄清卡片：把代码无法证明的业务背景（open_questions）转为待办澄清项。"""
    STATUS_CHOICES = [
        ("pending", "待澄清"),
        ("answered", "已澄清"),
        ("dismissed", "已忽略"),
    ]

    requirement = models.ForeignKey(Requirement, on_delete=models.CASCADE, related_name="clarifications")
    question = models.TextField(help_text="待澄清的业务背景问题")
    answer = models.TextField(blank=True, help_text="人工补充的答案")
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="pending")
    asked_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
        related_name="asked_clarifications",
    )
    answered_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
        related_name="answered_clarifications",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    answered_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "需求澄清卡片"
        verbose_name_plural = "需求澄清卡片"


class RequirementReverseJob(TimeStampedModel):
    """从被测对象（源码 + 运行地址）逆向生成需求的后台任务；最近一次的地址作为项目默认值。"""
    STATUS = [("running", "运行中"), ("done", "已完成"), ("failed", "失败"), ("cancelled", "已取消")]
    project = models.ForeignKey("projects.Project", on_delete=models.CASCADE, related_name="reverse_jobs")
    code_path = models.CharField(max_length=500)
    base_url = models.CharField(max_length=500, blank=True, default="")
    upgrade_existing = models.BooleanField(default=False, help_text="同名需求升级为新版本；否则跳过")
    status = models.CharField(max_length=12, choices=STATUS, default="running")
    stage = models.CharField(max_length=200, blank=True, default="")
    total = models.PositiveIntegerField(default=0)
    processed = models.PositiveIntegerField(default=0)
    result = models.JSONField(default=dict, blank=True, help_text="盘点数量、覆盖率、未覆盖清单、未读文件与新增需求")
    error = models.TextField(blank=True, default="")
    document = models.ForeignKey(RequirementDocument, null=True, blank=True, on_delete=models.SET_NULL)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-id"]


class ProjectCodeSource(TimeStampedModel):
    """项目关联的代码仓库源：支持前后端分离多仓或全栈单仓，来源为本地目录或 GitHub（含私有仓库加密 Token）。"""
    ROLE_CHOICES = [
        ("frontend", "前端仓库"),
        ("backend", "后端仓库"),
        ("fullstack", "全栈/单仓"),
    ]
    SOURCE_TYPE_CHOICES = [
        ("local", "本地目录"),
        ("github", "GitHub 仓库"),
    ]

    project = models.ForeignKey("projects.Project", on_delete=models.CASCADE, related_name="code_sources")
    name = models.CharField(max_length=120, blank=True, default="")
    role = models.CharField(max_length=20, choices=ROLE_CHOICES, default="fullstack")
    source_type = models.CharField(max_length=20, choices=SOURCE_TYPE_CHOICES, default="local")
    local_path = models.CharField(max_length=800, blank=True, default="")
    repo_url = models.CharField(max_length=500, blank=True, default="")
    branch = models.CharField(max_length=120, blank=True, default="")
    subpath = models.CharField(max_length=300, blank=True, default="")
    access_token = EncryptedTextField(blank=True, default="")
    enabled = models.BooleanField(default=True)
    last_commit_sha = models.CharField(max_length=64, blank=True, default="")
    last_synced_at = models.DateTimeField(null=True, blank=True)
    last_error = models.TextField(blank=True, default="")

    class Meta:
        ordering = ["id"]
        verbose_name = "项目代码仓库源"
        verbose_name_plural = "项目代码仓库源"


class RequirementMiningRun(TimeStampedModel):
    """双源需求深度挖掘任务记录：保存某次挖掘的快照、前后端交叉映证矩阵、模块树、草稿与完整 PRD。"""
    STATUS_CHOICES = [
        ("pending", "待启动"),
        ("running", "挖掘中"),
        ("done", "已完成"),
        ("error", "失败"),
        ("cancelled", "已取消"),
    ]

    project = models.ForeignKey("projects.Project", on_delete=models.CASCADE, related_name="mining_runs")
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="pending")
    stage = models.CharField(max_length=200, blank=True, default="")
    progress = models.PositiveIntegerField(default=0)
    options = models.JSONField(default=dict, blank=True)
    source_snapshot = models.JSONField(default=list, blank=True)
    stack_profile = models.JSONField(default=dict, blank=True)
    stats = models.JSONField(default=dict, blank=True)
    cross_verify_report = models.JSONField(default=dict, blank=True)
    module_tree = models.JSONField(default=list, blank=True)
    draft_requirements = models.JSONField(default=list, blank=True)
    review_summary = models.JSONField(default=dict, blank=True)
    events = models.JSONField(default=list, blank=True)
    prd_markdown = models.TextField(blank=True, default="")
    prd_document = models.ForeignKey(
        RequirementDocument, null=True, blank=True, on_delete=models.SET_NULL, related_name="mining_runs",
    )
    cancel_requested = models.BooleanField(default=False)
    error = models.TextField(blank=True, default="")
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="mining_runs",
    )
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "需求深度挖掘任务"
        verbose_name_plural = "需求深度挖掘任务"


class BehaviorReview(TimeStampedModel):
    """一个固定场景的观察与人工验收决定。发布后保留完整输入与产物。"""
    project = models.ForeignKey("projects.Project", on_delete=models.CASCADE, related_name="behavior_reviews")
    study = models.ForeignKey("FlowStudy", null=True, on_delete=models.CASCADE, related_name="points")
    scenario_key = models.CharField(max_length=96)
    title = models.CharField(max_length=200)
    context = models.TextField()
    observations = models.JSONField(default=list)
    decision = models.JSONField(default=dict)
    revision = models.PositiveIntegerField(default=1)
    requirement_version = models.ForeignKey(RequirementVersion, null=True, on_delete=models.SET_NULL)
    testcase = models.ForeignKey("testcases.TestCase", null=True, on_delete=models.SET_NULL)
    plan = models.ForeignKey("executions.TestPlan", null=True, on_delete=models.SET_NULL)
    reviewed_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)
    published_at = models.DateTimeField(null=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["project", "scenario_key"], name="unique_behavior_scenario")]


class FlowStudy(TimeStampedModel):
    """Source observations, editable decisions and frozen plan for one exploration."""
    project = models.ForeignKey("projects.Project", on_delete=models.CASCADE, related_name="flow_studies")
    adapter = models.CharField(max_length=24)
    fingerprint = models.CharField(max_length=64)
    traces = models.JSONField()
    exploration = models.JSONField(default=dict)
    sources = models.JSONField(default=list)
    draft = models.JSONField(default=dict)
    revision = models.PositiveIntegerField(default=1)
    plan = models.ForeignKey("executions.TestPlan", null=True, on_delete=models.SET_NULL)
    published_at = models.DateTimeField(null=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)


class FlowCampaign(TimeStampedModel):
    study = models.ForeignKey(FlowStudy, on_delete=models.CASCADE, related_name="campaigns")
    results = models.JSONField(default=dict)
    revision = models.PositiveIntegerField(default=1)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)
