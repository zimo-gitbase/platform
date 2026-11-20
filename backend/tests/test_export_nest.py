"""NestJS 夹具导出：文件键、内容、凭据不外泄。

只用 Django 测试库，不依赖 Nest/Postgres（导入侧由 api/scripts/import-fixtures.js 负责）。
"""
import json
import os
import tempfile

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase as DjangoTestCase

from apps.defects.models import Defect
from apps.executions.models import TestLevelRun
from apps.projects.models import Project, ProjectKnowledge
from apps.testcases.models import CaseReview, TestCase

TOP_KEYS = {"projects", "knowledge", "testcases", "defects", "testLevelRuns", "caseReviews"}


class ExportNestFixturesTest(DjangoTestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("nestexport", password="x")
        self.project = Project.objects.create(
            name="导出项目", key="EXP", owner=self.user,
            db_url="postgresql://user:topsecret@127.0.0.1:5432/app",
        )
        self.sections = {
            "requirements": [{"code": "REQ-1", "title": "登录"}],
            "apis": [{"method": "GET", "path": "/login"}],
            "data_model": [{"name": "users", "columns": [{"name": "id", "type": "int"}]}],
            "code_map": {"files": 7},
            "elements": {"element_count": 3, "page_count": 1},
            "stack_profile": {"capabilities": {"database": [{"tech": "sqlite"}]}, "platforms": ["api"]},
            "capability_matrix": {"supported": [], "gaps": []},
            "history": {"testcases": 1, "executions": 0},
        }
        # db_path 在 Django 侧已是密文：导出必须原样搬运、不解密
        self.sources = {"db_path": "gAAAAAB-ciphertext-not-plaintext", "schema_from": "code"}
        ProjectKnowledge.objects.create(
            project=self.project, version=3, status="ready",
            sections=self.sections, sources=self.sources,
        )
        self.case = TestCase.objects.create(
            project=self.project, code="TC-1", title="登录成功", kind="api",
            tags=["api", "smoke"],
        )
        self.defect = Defect.objects.create(
            project=self.project, code="BUG-1", title="登录 500", severity="major",
            status="fixed", source="fuzz",
        )
        TestLevelRun.objects.create(
            project=self.project, level="unit", source="junit", total=8,
            passed=6, failed=1, skipped=1, duration_ms=420,
        )
        CaseReview.objects.create(
            case=self.case, action="approve", note="场景覆盖足够", reviewer=self.user,
        )

    def _export(self):
        tmpdir = tempfile.mkdtemp(prefix="nest-fixtures-")
        self.addCleanup(lambda: [os.remove(os.path.join(tmpdir, f)) for f in os.listdir(tmpdir)])
        out = os.path.join(tmpdir, "nest-fixtures.json")
        call_command("export_nest_fixtures", out=out, indent=2, verbosity=0)
        with open(out, encoding="utf-8") as fh:
            raw = fh.read()
        return out, raw, json.loads(raw)

    def test_file_keys(self):
        out, raw, data = self._export()
        self.assertTrue(os.path.isfile(out))
        self.assertEqual(set(data), TOP_KEYS)

        self.assertEqual(len(data["projects"]), 1)
        self.assertEqual(set(data["projects"][0]), {"id", "key", "name"})
        self.assertEqual(data["projects"][0]["id"], self.project.id)
        self.assertEqual(data["projects"][0]["key"], "EXP")

        self.assertEqual(len(data["knowledge"]), 1)
        self.assertEqual(set(data["knowledge"][0]),
                         {"projectId", "sections", "sources", "status", "version"})
        self.assertEqual(len(data["testcases"]), 1)
        self.assertEqual(set(data["testcases"][0]), {"projectId", "code", "tags"})
        self.assertEqual(len(data["defects"]), 1)
        self.assertEqual(set(data["defects"][0]),
                         {"projectId", "code", "source", "severity", "status"})
        self.assertEqual(len(data["testLevelRuns"]), 1)
        self.assertEqual(set(data["testLevelRuns"][0]),
                         {"projectId", "level", "source", "total", "passed", "failed",
                          "skipped", "durationMs", "createdAt"})
        self.assertEqual(len(data["caseReviews"]), 1)
        self.assertEqual(set(data["caseReviews"][0]),
                         {"projectId", "caseCode", "action", "note", "reviewer", "createdAt"})

    def test_knowledge_content(self):
        _, _, data = self._export()
        snap = data["knowledge"][0]
        self.assertEqual(snap["projectId"], self.project.id)
        self.assertEqual(snap["status"], "ready")
        self.assertEqual(snap["version"], 3)
        self.assertEqual(snap["sections"], self.sections)
        # 密文原样搬运：可被 Nest 侧保存，但解不出明文（也不该解）
        self.assertEqual(snap["sources"], self.sources)
        self.assertIn("gAAAAAB-ciphertext-not-plaintext", json.dumps(data, ensure_ascii=False))

    def test_rows_content(self):
        _, _, data = self._export()
        self.assertEqual(data["testcases"][0],
                         {"projectId": self.project.id, "code": "TC-1", "tags": ["api", "smoke"]})
        self.assertEqual(data["defects"][0],
                         {"projectId": self.project.id, "code": "BUG-1", "source": "fuzz",
                          "severity": "major", "status": "fixed"})
        run = data["testLevelRuns"][0]
        self.assertEqual((run["level"], run["source"], run["total"], run["passed"],
                          run["failed"], run["skipped"], run["durationMs"]),
                         ("unit", "junit", 8, 6, 1, 1, 420))
        self.assertRegex(run["createdAt"], r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}.*\+00:00$")
        review = data["caseReviews"][0]
        self.assertEqual((review["projectId"], review["caseCode"], review["action"]),
                         (self.project.id, "TC-1", "approve"))
        self.assertEqual(review["note"], "场景覆盖足够")
        self.assertEqual(review["reviewer"], self.user.username)

    def test_no_credentials_leak(self):
        _, raw, data = self._export()
        self.assertNotIn("db_url", raw)
        self.assertNotIn("topsecret", raw)
        self.assertNotIn("password", raw)
        # 没有知识快照的项目不产生 knowledge 行
        Project.objects.create(name="空项目", key="EMPTY", owner=self.user)
        _, _, again = self._export()
        self.assertEqual([k["projectId"] for k in again["knowledge"]], [self.project.id])

    def test_project_filter(self):
        other = Project.objects.create(name="别的项目", key="OTHER", owner=self.user)
        TestCase.objects.create(project=other, code="TC-9", title="别的", kind="api", tags=["ui"])
        tmpdir = tempfile.mkdtemp(prefix="nest-fixtures-")
        self.addCleanup(lambda: [os.remove(os.path.join(tmpdir, f)) for f in os.listdir(tmpdir)])
        out = os.path.join(tmpdir, "one.json")
        call_command("export_nest_fixtures", out=out, project="EXP", verbosity=0)
        with open(out, encoding="utf-8") as fh:
            data = json.load(fh)
        self.assertEqual([p["key"] for p in data["projects"]], ["EXP"])
        self.assertEqual([c["code"] for c in data["testcases"]], ["TC-1"])
