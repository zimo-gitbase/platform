"""ISO 29119 测试级别覆盖：单元/集成 JUnit 报告导入、接口、测试计划/过程审计联动。"""
from django.test import TestCase as DjangoTestCase, Client, override_settings
from django.contrib.auth import get_user_model

from apps.projects.models import Project
from apps.projects.standards import build_test_plan, process_audit
from apps.executions.models import TestLevelRun
from apps.executions.testlevels import parse_junit, import_report, MAX_XML_BYTES

# 2 个 testcase：1 个 failure、1 个 skipped（通过数为 0，用来验证三类计数互不串）
JUNIT = """<?xml version="1.0" encoding="UTF-8"?>
<testsuites name="unit-suite">
  <testsuite name="apps.executions.tests" tests="2" failures="1" errors="0" skipped="1" time="0.42">
    <testcase classname="tests.Level" name="test_fail" time="0.20">
      <failure message="assert 1 == 2" type="AssertionError">Traceback ...</failure>
    </testcase>
    <testcase classname="tests.Level" name="test_skip" time="0.10">
      <skipped message="no database"/>
    </testcase>
  </testsuite>
</testsuites>"""


class TestLevelParseTest(DjangoTestCase):
    def test_parse_counts(self):
        out = parse_junit(JUNIT)
        self.assertEqual(out["total"], 2)
        self.assertEqual(out["failed"], 1)
        self.assertEqual(out["skipped"], 1)
        self.assertEqual(out["passed"], 0)
        self.assertEqual(out["duration_ms"], 300)
        self.assertEqual(out["report"]["failures"][0]["message"], "assert 1 == 2")
        self.assertEqual(out["report"]["suites"][0]["name"], "apps.executions.tests")

    def test_doctype_rejected(self):
        bad = JUNIT.replace("<?xml version=\"1.0\" encoding=\"UTF-8\"?>",
                            "<?xml version=\"1.0\"?><!DOCTYPE foo [<!ENTITY xxe SYSTEM "
                            "\"file:///etc/passwd\">]>")
        with self.assertRaises(ValueError) as ctx:
            parse_junit(bad)
        self.assertIn("ENTITY", str(ctx.exception))

    def test_oversize_rejected(self):
        with self.assertRaises(ValueError) as ctx:
            parse_junit("<testsuites>" + " " * (MAX_XML_BYTES + 1) + "</testsuites>")
        self.assertIn("5MB", str(ctx.exception))

    def test_broken_xml_message(self):
        with self.assertRaises(ValueError) as ctx:
            parse_junit("<testsuites><testsuite>")
        self.assertIn("解析失败", str(ctx.exception))

    def test_no_testcase_rejected(self):
        with self.assertRaises(ValueError) as ctx:
            parse_junit("<testsuites><testsuite name='empty'/></testsuites>")
        self.assertIn("testcase", str(ctx.exception))


class TestLevelImportTest(DjangoTestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("lvl", password="x")
        self.project = Project.objects.create(name="级别项目", key="LVL", owner=self.user)

    def test_import_creates_run(self):
        out = import_report(self.project, "unit", JUNIT, user=self.user)
        self.assertIn("run_id", out)
        self.assertEqual(out["total"], 2)
        self.assertEqual(out["failed"], 1)
        run = TestLevelRun.objects.get(id=out["run_id"])
        self.assertEqual(run.level, "unit")
        self.assertEqual(run.source, "junit")
        self.assertEqual(run.created_by, self.user)
        self.assertEqual(run.report["case_count"], 2)
        self.assertIn("导入 2 条 JUnit", out["summary"])

    def test_invalid_level_rejected(self):
        with self.assertRaises(ValueError) as ctx:
            import_report(self.project, "smoke", JUNIT)
        self.assertIn("未知测试级别", str(ctx.exception))
        self.assertEqual(TestLevelRun.objects.count(), 0)

    @override_settings(PLATFORM_AUTH_REQUIRED=False)
    def test_get_list(self):
        c = Client()
        r = c.get(f"/api/projects/{self.project.id}/test-levels")
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(r.json()["runs"], [])
        import_report(self.project, "integration", JUNIT)
        r = c.get(f"/api/projects/{self.project.id}/test-levels")
        body = r.json()
        self.assertEqual(len(body["runs"]), 1)
        self.assertEqual(body["runs"][0]["level"], "integration")
        self.assertEqual(body["runs"][0]["total"], 2)
        self.assertIn("unit", [x["code"] for x in body["levels"]])

    @override_settings(PLATFORM_AUTH_REQUIRED=False)
    def test_post_import_and_idempotent_rows(self):
        c = Client()
        r = c.post(f"/api/projects/{self.project.id}/test-levels",
                   data={"level": "unit", "xml": JUNIT},
                   content_type="application/json")
        self.assertEqual(r.status_code, 201, r.content)
        body = r.json()
        self.assertEqual(body["level"], "unit")
        self.assertTrue(TestLevelRun.objects.filter(id=body["run_id"]).exists())
        c.post(f"/api/projects/{self.project.id}/test-levels",
               data={"level": "integration", "xml": JUNIT}, content_type="application/json")
        rows = c.get(f"/api/projects/{self.project.id}/test-levels").json()["runs"]
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["level"], "integration")  # 最近导入在前

    @override_settings(PLATFORM_AUTH_REQUIRED=False)
    def test_invalid_xml_400(self):
        c = Client()
        r = c.post(f"/api/projects/{self.project.id}/test-levels",
                   data={"level": "unit", "xml": "<testsuites><oops>"},
                   content_type="application/json")
        self.assertEqual(r.status_code, 400, r.content)
        self.assertIn("解析失败", r.json()["error"])
        r = c.post(f"/api/projects/{self.project.id}/test-levels",
                   data={"level": "smoke", "xml": JUNIT}, content_type="application/json")
        self.assertEqual(r.status_code, 400, r.content)
        r = c.post(f"/api/projects/{self.project.id}/test-levels",
                   data={"level": "unit", "xml": 123}, content_type="application/json")
        self.assertEqual(r.status_code, 400, r.content)
        self.assertEqual(TestLevelRun.objects.count(), 0)

    def test_plan_unit_level_covered_after_import(self):
        before = build_test_plan(self.project)
        unit_before = [l for l in before["levels"] if l["level"] == "单元测试"][0]
        self.assertFalse(unit_before["covered"])
        self.assertIn("缺口", unit_before["evidence"])
        import_report(self.project, "unit", JUNIT)
        after = build_test_plan(self.project)
        unit = [l for l in after["levels"] if l["level"] == "单元测试"][0]
        self.assertTrue(unit["covered"])
        self.assertEqual(unit["evidence"], "导入 2 条 JUnit，通过 0/失败 1")
        self.assertIn("| 单元测试 | 是 |", after["markdown"])
        integ = [l for l in after["levels"] if l["level"] == "集成测试"][0]
        self.assertFalse(integ["covered"])  # 只导入了 unit，集成仍是缺口

    def test_process_audit_evidence_synced(self):
        out = process_audit(self.project)
        row = [r for r in out["rows"] if r["item"] == "测试执行"][0]
        self.assertIn("未导入 JUnit 报告", row["evidence"])
        import_report(self.project, "integration", JUNIT)
        row = [r for r in process_audit(self.project)["rows"] if r["item"] == "测试执行"][0]
        self.assertIn("已导入 JUnit", row["evidence"])
        self.assertIn("集成 2 条，通过 0/失败 1", row["evidence"])
        self.assertEqual(process_audit(self.project)["summary"]["total"], 11)
