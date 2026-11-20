"""项目报告二级缓存：命中、写库失效、显式关闭。"""
from django.test import TestCase
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.contrib.auth import get_user_model

from apps.projects.models import Project
from apps.defects.models import Defect
from apps.executions.reports import build_project_report


class ReportCacheTest(TestCase):
    def setUp(self):
        user = get_user_model().objects.create_user("cache", password="x")
        self.project = Project.objects.create(name="缓存", key="CACHE", owner=user)

    def _queries(self, **kw):
        with CaptureQueriesContext(connection) as ctx:
            build_project_report(self.project, **kw)
        return len(ctx.captured_queries)

    def test_hit_and_invalidate_on_write(self):
        first = self._queries()
        self.assertGreater(first, 0)
        second = self._queries()
        self.assertEqual(second, 0)  # 命中缓存
        Defect.objects.create(project=self.project, code="C-1", title="新缺陷", severity="minor")
        third = self._queries()
        self.assertGreater(third, 0)  # 写库后失效

    def test_use_cache_false_bypasses(self):
        self._queries()
        self.assertGreater(self._queries(use_cache=False), 0)
