"""IDOR：登录用户不能通过对象 ID 访问其它项目的对象。"""
import json
import os

from django.test import TestCase as DjangoTestCase, Client, override_settings
from django.contrib.auth import get_user_model

from apps.projects.models import Project, ProjectMember, ReproductionCase, TaskCheck
from apps.testcases.models import ExploratoryRun
from apps.executions.models import AppiumDevice


class IsolationIdorTest(DjangoTestCase):
    def setUp(self):
        self.a = get_user_model().objects.create_user("owner-a", password="x")
        self.b = get_user_model().objects.create_user("user-b", password="x")
        self.pa = Project.objects.create(name="A", key="PA", owner=self.a)
        self.pb = Project.objects.create(name="B", key="PB", owner=self.b)
        ProjectMember.objects.create(project=self.pa, user=self.a, role="owner")
        ProjectMember.objects.create(project=self.pb, user=self.b, role="owner")
        self.run = ExploratoryRun.objects.create(project=self.pa, base_url="http://x",
                                                 strategy="mixed", target="GET /x",
                                                 scenario_count=1, summary={})
        self.repro = ReproductionCase.objects.create(project=self.pa, name="r",
                                                     steps=[{"method": "GET", "path": "/"}])
        self.device = AppiumDevice.objects.create(project=self.pa, name="d",
                                                  appium_url="http://127.0.0.1:4723",
                                                  platform="android")
        self.check = TaskCheck.objects.create(project=self.pa, name="c", kind="redis_len",
                                              config={"queue": "q", "max": 0})

    def _client(self):
        c = Client(); c.force_login(self.b); return c

    @override_settings(PLATFORM_AUTH_REQUIRED=False)
    def test_other_project_objects_forbidden(self):
        with self.settings():
            os.environ["PLATFORM_ENFORCE_PROJECT_ISOLATION"] = "1"
            try:
                c = self._client()
                urls = [
                    f"/api/exploratory-runs/{self.run.id}",
                    f"/api/reproductions/{self.repro.id}/run",
                    f"/api/devices/{self.device.id}/release",
                    f"/api/task-checks/{self.check.id}",
                ]
                for url in urls:
                    r = c.post(url, data="{}", content_type="application/json") if "run" in url or "release" in url else c.get(url)
                    self.assertEqual(r.status_code, 403, f"{url} -> {r.status_code} {r.content[:120]}")
            finally:
                os.environ.pop("PLATFORM_ENFORCE_PROJECT_ISOLATION", None)

    @override_settings(PLATFORM_AUTH_REQUIRED=False)
    def test_own_project_allowed(self):
        c = Client(); c.force_login(self.a)
        os.environ["PLATFORM_ENFORCE_PROJECT_ISOLATION"] = "1"
        try:
            r = c.get(f"/api/exploratory-runs/{self.run.id}")
            self.assertEqual(r.status_code, 200, r.content)
        finally:
            os.environ.pop("PLATFORM_ENFORCE_PROJECT_ISOLATION", None)


class ViewerReadOnlyTest(DjangoTestCase):
    def setUp(self):
        self.owner = get_user_model().objects.create_user("v-owner", password="x")
        self.viewer = get_user_model().objects.create_user("v-viewer", password="x")
        self.project = Project.objects.create(name="V", key="VP", owner=self.owner)
        ProjectMember.objects.create(project=self.project, user=self.owner, role="owner")
        ProjectMember.objects.create(project=self.project, user=self.viewer, role="viewer")

    @override_settings(PLATFORM_AUTH_REQUIRED=False)
    def test_viewer_can_read_but_not_write(self):
        c = Client(); c.force_login(self.viewer)
        os.environ["PLATFORM_ENFORCE_PROJECT_ISOLATION"] = "1"
        try:
            self.assertEqual(c.get(f"/api/projects/{self.project.id}/devices").status_code, 200)
            r = c.post(f"/api/projects/{self.project.id}/devices",
                       data=json.dumps({"name": "d", "appium_url": "http://127.0.0.1:4723",
                                        "platform": "android"}),
                       content_type="application/json")
            self.assertEqual(r.status_code, 403, r.content)
            owner = Client(); owner.force_login(self.owner)
            r = owner.post(f"/api/projects/{self.project.id}/devices",
                           data=json.dumps({"name": "d", "appium_url": "http://127.0.0.1:4723",
                                            "platform": "android"}),
                           content_type="application/json")
            self.assertEqual(r.status_code, 201, r.content)
        finally:
            os.environ.pop("PLATFORM_ENFORCE_PROJECT_ISOLATION", None)
