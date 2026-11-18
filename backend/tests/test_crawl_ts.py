"""迁移第二步（爬虫移植 TS）接线测试：

- TS 路径：_run_job_ts 轮询 runner 快照，事件流经与本地路径同一套入库逻辑，
  页面/元素/截图/登录标记正确落库，任务正常收尾。
- 分发选择：runner 可达走 TS、不可达回退本地 Python 爬虫。
- 服务中断：快照取不到时任务以 error 收尾，不悬挂在 running。
runner 用桩替身，不依赖真实服务（真实联调在实机验证环节做）。
"""
import time
from unittest import mock

from django.test import TestCase as DjangoTestCase

from apps.elements import crawler as crawler_mod
from apps.elements import ts_crawl as ts_mod
from apps.elements.models import CrawlJob, PageObject, UiElement
from apps.projects.models import Project

URL = "http://127.0.0.1:8908/demo"
PAGE_PAYLOAD = {
    "url": URL, "title": "演示页", "view_name": "首页", "signature": "sig1",
    "click_path": [],
    "elements": [{"name": "登录按钮",
                  "locators": [{"strategy": "css", "value": "#login", "score": 90}],
                  "region": "主体", "box": {"x": 1, "y": 2, "w": 30, "h": 10}}],
}
EVENTS_ROUND1 = [
    {"__visiting__": URL, "__view__": "首页"},
    {"__shot__": True, "vp": [1280, 800], "image": "aGVsbG8="},
    PAGE_PAYLOAD,
]
EVENTS_FULL = EVENTS_ROUND1 + [
    {"__summary__": {"pages": 1, "login_performed": True, "errors": []}}]


class CrawlTsWiringTest(DjangoTestCase):
    def setUp(self):
        from django.contrib.auth import get_user_model
        owner = get_user_model().objects.create_user("crawlts")
        self.project = Project.objects.create(name="爬虫迁移", key="CRTS", owner=owner)
        self.job = CrawlJob.objects.create(
            project=self.project, start_url=URL, max_pages=5, timeout_seconds=60)

    def test_ts_path_ingests_and_finishes(self):
        snaps = [{"status": "running", "events": EVENTS_ROUND1},
                 {"status": "done", "events": EVENTS_FULL}]
        with mock.patch.object(ts_mod, "start", return_value="crawl-1"), \
             mock.patch.object(ts_mod, "snapshot", side_effect=snaps), \
             mock.patch.object(ts_mod, "cancel", return_value=None):
            crawler_mod._run_job_ts(self.job.id, {"start_url": URL})
        job = CrawlJob.objects.get(id=self.job.id)
        self.assertEqual(job.status, "done")
        self.assertEqual(job.pages_done, 1)
        self.assertEqual(job.elements_done, 1)
        self.assertTrue(job.login_performed)
        page = PageObject.objects.get(project=self.project)
        self.assertEqual(page.name, "首页")
        self.assertEqual(page.shot_data, "aGVsbG8=")  # 截图挂到了对应视图
        self.assertEqual(UiElement.objects.filter(page_object=page).count(), 1)

    def test_dispatch_prefers_ts_and_falls_back(self):
        with mock.patch.object(ts_mod, "available", return_value=True), \
             mock.patch.object(crawler_mod, "_run_job_ts") as m_ts, \
             mock.patch.object(crawler_mod, "_run_job") as m_py:
            result = crawler_mod.start_crawl(self.project, URL)
            self.assertTrue(result["ok"])
            time.sleep(0.3)
            self.assertTrue(m_ts.called)
            self.assertFalse(m_py.called)
        with mock.patch.object(ts_mod, "available", return_value=False), \
             mock.patch.object(crawler_mod, "_run_job_ts") as m_ts, \
             mock.patch.object(crawler_mod, "_run_job") as m_py:
            result = crawler_mod.start_crawl(self.project, URL)
            self.assertTrue(result["ok"])
            time.sleep(0.3)
            self.assertTrue(m_py.called)
            self.assertFalse(m_ts.called)

    def test_snapshot_loss_finishes_with_error(self):
        with mock.patch.object(ts_mod, "start", return_value="crawl-9"), \
             mock.patch.object(ts_mod, "snapshot", return_value=None):
            crawler_mod._run_job_ts(self.job.id, {"start_url": URL})
        job = CrawlJob.objects.get(id=self.job.id)
        self.assertEqual(job.status, "error")
        self.assertIn("连接中断", job.message)
