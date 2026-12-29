from django.db import models
from apps.core.project_visibility import VisibleProjectManager
from apps.core.models import TimeStampedModel

class PageObject(TimeStampedModel):
    objects = VisibleProjectManager('project')
    all_objects = models.Manager()
    project = models.ForeignKey("projects.Project", on_delete=models.CASCADE, related_name="page_objects")
    url_template = models.CharField(max_length=500)
    title = models.CharField(max_length=300, blank=True)
    name = models.CharField(max_length=200, blank=True, default="")  # 视图面包屑名（如 首页 › 订单管理）
    click_path = models.JSONField(default=list)  # 到达该视图的点击路径（自动抓取时记录）
    shot_data = models.TextField(blank=True, default="")  # 抓取时的视图截图（JPEG base64）
    shot_vp = models.JSONField(default=list)  # 截图视口 [宽, 高]，元素坐标按此换算
    page_fingerprint = models.CharField(max_length=64)
    # 移动端页面（Appium page_source 采集）：platform 为空 = 浏览器页面，非空 = android/ios
    platform = models.CharField(max_length=20, blank=True, default="", db_index=True)
    source = models.CharField(max_length=20, blank=True, default="")  # extension/crawler/appium
    class Meta:
        unique_together = ("project", "page_fingerprint")

class UiElement(TimeStampedModel):
    """元素库：多候选定位 + 稳定性评分，来源含浏览器插件回传。"""
    objects = VisibleProjectManager('page_object__project')
    all_objects = models.Manager()
    page_object = models.ForeignKey(PageObject, on_delete=models.CASCADE, related_name="elements")
    name = models.CharField(max_length=200)
    semantic = models.CharField(max_length=300, blank=True)
    locators = models.JSONField(default=list)  # [{strategy, value, score}]
    region = models.CharField(max_length=20, blank=True, default="")  # 导航/页头/主体/弹窗/页脚
    covered = models.BooleanField(default=False)  # 抓取时被弹窗/遮罩盖住（截图上看不见）
    box = models.JSONField(default=dict)  # 抓取时在视口中的位置 {x, y, w, h}
    fingerprint = models.CharField(max_length=64)
    source = models.CharField(max_length=20, default="extension")
    status = models.CharField(max_length=20, default="valid")
    class Meta:
        unique_together = ("page_object", "fingerprint")

class CrawlJob(TimeStampedModel):
    """自动抓取任务：后台线程驱动，进度事件实时写入 events，
    前端通过 SSE 流或轮询快照看到当前在抓哪个页面。"""
    objects = VisibleProjectManager('project')
    all_objects = models.Manager()
    project = models.ForeignKey("projects.Project", on_delete=models.CASCADE, related_name="crawl_jobs")
    status = models.CharField(max_length=20, default="running")  # running/done/error/timeout/cancelled
    start_url = models.CharField(max_length=500)
    max_pages = models.IntegerField(default=30)
    timeout_seconds = models.IntegerField(default=300)
    current_url = models.CharField(max_length=500, blank=True)
    pages_done = models.IntegerField(default=0)
    elements_done = models.IntegerField(default=0)
    login_performed = models.BooleanField(default=False)
    errors = models.JSONField(default=list)
    events = models.JSONField(default=list)  # [{type: stage/visiting/page/done/..., ...}]
    message = models.CharField(max_length=500, blank=True)
    cancel_requested = models.BooleanField(default=False)
    finished_at = models.DateTimeField(null=True, blank=True)
