"""对抗性输入（第二批）：误导性成功 / scheme / 类型错误。"""
import json
from django.test import TestCase as DjangoTestCase, Client, override_settings
from django.contrib.auth import get_user_model
from apps.projects.models import Project
from apps.testcases.models import TestCase, TestCaseVersion


class BadInput2Test(DjangoTestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("adv2", password="x")
        self.project = Project.objects.create(name="对抗2", key="ADV2", owner=self.user)
        self.web = TestCase.objects.create(project=self.project, code="W-1", title="web",
                                           kind="ui", current_version=1, tags=["platform:web"])
        TestCaseVersion.objects.create(testcase=self.web, version_no=1, steps=[], test_data={})

    def post(self, url, body):
        return Client().post(url, data=json.dumps(body), content_type="application/json")

    @override_settings(PLATFORM_AUTH_REQUIRED=False)
    def test_apply_assertions_without_db_rows_is_error(self):
        r = self.post(f"/api/testcases/{self.web.id}/assertions/apply",
                      {"assertions": [{"kind": "api", "title": "x"}]})
        self.assertEqual(r.status_code, 400, r.content)

    @override_settings(PLATFORM_AUTH_REQUIRED=False)
    def test_ui_explore_requires_http_scheme(self):
        r = self.post(f"/api/testcases/{self.web.id}/run-ui-explore",
                      {"base_url": "ftp://example.com"})
        self.assertEqual(r.status_code, 400, r.content)

    @override_settings(PLATFORM_AUTH_REQUIRED=False)
    def test_attribution_labels_must_be_list(self):
        r = self.post(f"/api/projects/{self.project.id}/benchmarks/attribution",
                      {"labels": "abc"})
        self.assertEqual(r.status_code, 400, r.content)

    @override_settings(PLATFORM_AUTH_REQUIRED=False)
    def test_test_level_run_bad_timeout(self):
        r = self.post(f"/api/projects/{self.project.id}/test-levels/run",
                      {"level": "unit", "command": "echo hi", "timeout": "abc"})
        self.assertEqual(r.status_code, 400, r.content)
