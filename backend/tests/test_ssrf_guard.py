"""SSRF 防护：云元数据地址不能被当作内网目标。"""
from django.test import TestCase
from django.contrib.auth import get_user_model
from apps.projects.models import Project
from apps.projects.security_scan import host_allowed


class SsrfGuardTest(TestCase):
    def setUp(self):
        u = get_user_model().objects.create_user("ssrf", password="x")
        self.p = Project.objects.create(name="s", key="SSRFX", owner=u)

    def test_link_local_blocked(self):
        for url in ("http://169.254.169.254/latest/meta-data/",
                    "http://[fe80::1]/",
                    "http://169.254.1.1/"):
            self.assertFalse(host_allowed(self.p, url), url)

    def test_local_and_private_allowed(self):
        for url in ("http://127.0.0.1:8000/", "http://10.0.0.5/", "http://192.168.1.10/"):
            self.assertTrue(host_allowed(self.p, url), url)

    def test_explicit_allowlist_still_wins(self):
        self.p.allowed_hosts = ["169.254.169.254"]
        self.p.save(update_fields=["allowed_hosts"])
        self.assertTrue(host_allowed(self.p, "http://169.254.169.254/"))
