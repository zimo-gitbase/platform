"""安装/升级检查：packages.verify_package 与 TaskCheck(kind=package_verify)。

覆盖：sha256 匹配/不匹配、文件不存在、非 darwin 不伪造签名、macOS 工具缺失→error、
TaskCheck 的 pass / fail（建缺陷）/ error（不建缺陷）。
"""
import hashlib
import tempfile
from pathlib import Path
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import TestCase

from apps.defects.models import Defect
from apps.executions import packages, taskcheck
from apps.projects.models import Project, TaskCheck


class VerifyPackageTest(TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.pkg = Path(self.tmp.name) / "app-installer.pkg"
        self.pkg.write_bytes(b"fake-installer-payload" * 200)
        self.sha = hashlib.sha256(self.pkg.read_bytes()).hexdigest()

    def test_sha256_match_passes(self):
        out = packages.verify_package(str(self.pkg), expected_sha256=self.sha)
        self.assertTrue(out["passed"])
        self.assertEqual(out["error"], "")
        self.assertEqual(out["detail"]["sha256"], self.sha)
        self.assertEqual(out["detail"]["expected"], self.sha)
        self.assertEqual(out["detail"]["size"], self.pkg.stat().st_size)
        self.assertEqual(out["detail"]["path"], str(self.pkg))

    def test_sha256_mismatch_fails(self):
        out = packages.verify_package(str(self.pkg), expected_sha256="0" * 64)
        self.assertFalse(out["passed"])
        self.assertEqual(out["error"], "")
        self.assertIn("sha256", out["message"])

    def test_without_expected_only_checks_existence(self):
        out = packages.verify_package(str(self.pkg))
        self.assertTrue(out["passed"])
        self.assertEqual(out["detail"]["expected"], "")

    def test_missing_file_is_error(self):
        out = packages.verify_package(str(Path(self.tmp.name) / "nope.pkg"), self.sha)
        self.assertFalse(out["passed"])
        self.assertIn("不存在", out["error"])

    def test_directory_is_error(self):
        out = packages.verify_package(str(Path(self.tmp.name)))
        self.assertFalse(out["passed"])
        self.assertIn("不是文件", out["error"])

    def test_malformed_expected_is_error(self):
        out = packages.verify_package(str(self.pkg), expected_sha256="not-a-sha")
        self.assertFalse(out["passed"])
        self.assertIn("expected_sha256", out["error"])

    def test_empty_file_fails_size_check(self):
        empty = Path(self.tmp.name) / "empty.pkg"
        empty.write_bytes(b"")
        out = packages.verify_package(str(empty))
        self.assertFalse(out["passed"])
        self.assertIn("0 字节", out["message"])

    def test_codesign_not_supported_off_darwin(self):
        with mock.patch("apps.executions.packages.platform.system", return_value="Linux"):
            out = packages.verify_package(str(self.pkg), expected_sha256=self.sha,
                                          check_codesign=True)
        self.assertTrue(out["passed"])
        sig = out["detail"]["codesign"]
        self.assertFalse(sig["supported"])
        self.assertFalse(sig["checked"])
        self.assertIsNone(sig["passed"])
        self.assertEqual(sig["commands"], [])
        self.assertIn("未校验", sig["message"])

    def test_missing_codesign_tools_is_error_on_darwin(self):
        with mock.patch("apps.executions.packages.platform.system", return_value="Darwin"), \
                mock.patch("apps.executions.packages.shutil.which", return_value=None):
            out = packages.verify_package(str(self.pkg), expected_sha256=self.sha,
                                          check_codesign=True)
        self.assertFalse(out["passed"])
        self.assertIn("codesign", out["error"])
        self.assertTrue(out["detail"]["codesign"]["supported"])

    def test_darwin_codesign_success(self):
        ok = {"cmd": "codesign --verify --deep --strict", "returncode": 0, "output": ""}
        with mock.patch("apps.executions.packages.platform.system", return_value="Darwin"), \
                mock.patch("apps.executions.packages.shutil.which", return_value="/usr/bin/tool"), \
                mock.patch("apps.executions.packages._run", return_value=ok):
            out = packages.verify_package(str(self.pkg), expected_sha256=self.sha,
                                          check_codesign=True)
        self.assertTrue(out["passed"])
        self.assertTrue(out["detail"]["codesign"]["checked"])
        self.assertTrue(out["detail"]["codesign"]["passed"])
        self.assertEqual(len(out["detail"]["codesign"]["commands"]), 2)

    def test_darwin_spctl_reject_fails(self):
        results = [
            {"cmd": "codesign --verify --deep --strict", "returncode": 0, "output": ""},
            {"cmd": "spctl --assess --type execute", "returncode": 3, "output": "rejected"},
        ]
        with mock.patch("apps.executions.packages.platform.system", return_value="Darwin"), \
                mock.patch("apps.executions.packages.shutil.which", return_value="/usr/bin/tool"), \
                mock.patch("apps.executions.packages._run", side_effect=results):
            out = packages.verify_package(str(self.pkg), expected_sha256=self.sha,
                                          check_codesign=True)
        self.assertFalse(out["passed"])
        self.assertEqual(out["error"], "")
        self.assertFalse(out["detail"]["codesign"]["passed"])
        self.assertIn("签名", out["message"])


class PackageVerifyTaskCheckTest(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("pkg", password="x")
        self.project = Project.objects.create(name="安装检查", key="PKG", owner=self.user)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.pkg = Path(self.tmp.name) / "setup.msi"
        self.pkg.write_bytes(b"installer-bytes")
        self.sha = hashlib.sha256(self.pkg.read_bytes()).hexdigest()

    def _check(self, config):
        return TaskCheck.objects.create(project=self.project, name="安装包校验",
                                         kind="package_verify", config=config)

    def test_pass(self):
        res = taskcheck.run_check(self._check({"path": str(self.pkg),
                                               "expected_sha256": self.sha}))
        self.assertEqual(res["status"], "pass")
        self.assertEqual(res["result"]["sha256"], self.sha)
        self.assertFalse(Defect.objects.exists())

    def test_fail_creates_defect(self):
        res = taskcheck.run_check(self._check({"path": str(self.pkg),
                                               "expected_sha256": "a" * 64}))
        self.assertEqual(res["status"], "fail")
        self.assertIn("sha256", res["result"]["message"])
        self.assertEqual(Defect.objects.count(), 1)

    def test_missing_path_is_error_without_defect(self):
        res = taskcheck.run_check(self._check({"path": str(Path(self.tmp.name) / "gone.msi")}))
        self.assertEqual(res["status"], "error")
        self.assertIn("不存在", res["result"]["error"])
        self.assertFalse(Defect.objects.exists())

    def test_kind_registered_in_choices(self):
        kinds = dict(TaskCheck.KIND)
        self.assertIn("package_verify", kinds)
