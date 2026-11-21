"""ISO 29119 过程级：测试计划与过程审计。"""
from django.test import TestCase as DjangoTestCase, Client, override_settings
from django.contrib.auth import get_user_model

from apps.projects.models import Project, ProjectKnowledge
from apps.projects.standards import build_test_plan, process_audit


class IsoProcessTest(DjangoTestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("iso", password="x")
        self.project = Project.objects.create(name="ISO 项目", key="ISO9", owner=self.user)
        ProjectKnowledge.objects.create(project=self.project, status="ready", sections={
            "requirements": [{"code": "REQ-1", "title": "登录"}],
            "apis": [{"method": "POST", "path": "/login"}],
            "data_model": [{"name": "users", "columns": [{"name": "id", "type": "int"}]}],
            "stack_profile": {"platforms": ["web", "api"], "capabilities": {}},
            "capability_matrix": {"supported": [], "gaps": []},
        })

    def test_plan_has_levels_and_criteria(self):
        plan = build_test_plan(self.project)
        self.assertEqual(len(plan["levels"]), 4)
        self.assertIn("系统测试", [l["level"] for l in plan["levels"]])
        self.assertTrue(plan["entry_criteria"])
        self.assertTrue(plan["exit_criteria"])
        self.assertIn("测试计划", plan["markdown"])
        self.assertIn("入口准则", plan["markdown"])

    def test_process_audit_rows(self):
        out = process_audit(self.project)
        self.assertEqual(out["summary"]["total"], 11)
        self.assertGreaterEqual(out["summary"]["supported"], 3)
        missing = [r for r in out["rows"] if r["status"] == "missing"]
        self.assertTrue(any("评审" in r["item"] or "测试计划" in r["item"] for r in missing))

    def test_write_case_without_data_check_is_flagged(self):
        from apps.testcases.models import TestCase, TestCaseVersion
        from apps.projects.standards import build_report
        case = TestCase.objects.create(project=self.project, code="W-1", title="写接口",
                                       kind="api", current_version=1, status="active")
        TestCaseVersion.objects.create(testcase=case, version_no=1, steps=[],
                                       test_data={"request": {"method": "POST", "path": "/x"}})
        report = build_report(self.project, use_cache=False)
        self.assertEqual(report["scope"]["write_cases_without_data_check"], ["W-1"])
        self.assertFalse([c for c in report["exit_criteria"]
                          if c["name"] == "写操作用例无数据断言"][0]["passed"])

    @override_settings(PLATFORM_AUTH_REQUIRED=False)
    def test_endpoints(self):
        c = Client()
        r = c.get(f"/api/projects/{self.project.id}/test-plan")
        self.assertEqual(r.status_code, 200, r.content)
        self.assertIn("markdown", r.json())
        r = c.get(f"/api/projects/{self.project.id}/process-audit")
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(r.json()["summary"]["total"], 11)

    @override_settings(PLATFORM_AUTH_REQUIRED=False)
    def test_parse_coverage_percentage_and_test_level_summary(self):
        import json
        from apps.executions.suttests import parse_coverage_percentage

        self.assertEqual(
            parse_coverage_percentage("Name Stmts Miss Cover\nTOTAL 120 18 85%"),
            85.0,
        )
        self.assertEqual(
            parse_coverage_percentage("All files |   82.5 |    75.0 |   90.0 |   82.5 |"),
            82.5,
        )
        self.assertEqual(
            parse_coverage_percentage("ok  github.com/org/pkg 0.4s coverage: 78.4% of statements"),
            78.4,
        )
        self.assertEqual(
            parse_coverage_percentage('<counter type="LINE" missed="20" covered="80"/>'),
            80.0,
        )

        junit_xml = """<?xml version="1.0" encoding="UTF-8"?>
        <testsuite name="unit" tests="1" failures="0" errors="0" skipped="0" time="0.1">
          <testcase classname="t.A" name="test_ok" time="0.1"/>
        </testsuite>"""
        c = Client()
        r = c.post(
            f"/api/projects/{self.project.id}/test-levels",
            data=json.dumps({
                "level": "unit",
                "xml": junit_xml,
                "coverage_output": "TOTAL 200 20 90%",
            }),
            content_type="application/json",
        )
        self.assertEqual(r.status_code, 201, r.content)
        self.assertEqual(r.json()["coverage_pct"], 90.0)

        r_list = c.get(f"/api/projects/{self.project.id}/test-levels")
        self.assertEqual(r_list.status_code, 200)
        self.assertEqual(r_list.json()["coverage_by_level"]["unit"], 90.0)

        plan = build_test_plan(self.project)
        unit_lv = [l for l in plan["levels"] if l["level"] == "单元测试"][0]
        self.assertIn("代码覆盖率 90.0%", unit_lv["evidence"])

    @override_settings(PLATFORM_AUTH_REQUIRED=False)
    def test_desktop_elements_and_page_object_export(self):
        import json

        c = Client()
        r = c.post(
            f"/api/projects/{self.project.id}/elements/desktop",
            data=json.dumps({
                "platform": "macos",
                "app_name": "BiliMusicDesktop",
                "page_name": "PlayerWindow",
                "controls": [
                    {"name": "播放按钮", "role": "AXButton", "identifier": "btn_play", "title": "播放"},
                    {"name": "音量滑块", "role": "AXSlider", "identifier": "slider_vol", "title": "音量"},
                ],
            }),
            content_type="application/json",
        )
        self.assertEqual(r.status_code, 201, r.content)
        page_id = r.json()["page_id"]
        self.assertEqual(r.json()["elements"], 2)

        r_get = c.get(f"/api/projects/{self.project.id}/elements/desktop")
        self.assertEqual(r_get.status_code, 200)
        self.assertEqual(r_get.json()["total_elements"], 2)

        r_po_py = c.get(f"/api/projects/{self.project.id}/elements/page-object?page_id={page_id}&lang=python")
        self.assertEqual(r_po_py.status_code, 200)
        self.assertIn("class PlayerwindowPage:", r_po_py.json()["code"])
        self.assertIn("btn_play", r_po_py.json()["code"])

        r_po_ts = c.get(f"/api/projects/{self.project.id}/elements/page-object?page_id={page_id}&lang=ts")
        self.assertEqual(r_po_ts.status_code, 200)
        self.assertIn("export class PlayerwindowPage", r_po_ts.json()["code"])

    @override_settings(PLATFORM_AUTH_REQUIRED=False)
    def test_iso_maintainability_portability_and_audit_history(self):
        import json
        from apps.testcases.models import TestCase

        c = Client()
        # 1. 初次过程审计生成版本 v1
        out1 = process_audit(self.project)
        self.assertEqual(out1["version"], 1)
        self.assertEqual(len(out1["history"]), 1)

        # 2. 状态未变化时不重复产生新版本
        out2 = process_audit(self.project)
        self.assertEqual(out2["version"], 1)

        # 3. 新增可维护性/可移植性测试用例后，审计状态变化，自动记录版本 v2
        TestCase.objects.create(
            project=self.project,
            code="TC-M1",
            title="模块可维护性检查",
            kind="api",
            tags=["类型:可维护性", "platform:api"],
        )
        out3 = process_audit(self.project)
        self.assertEqual(out3["version"], 2)
        self.assertEqual(len(out3["history"]), 2)

        # 4. 支持导入 maintainability / portability 级别的测试报告
        junit_xml = """<?xml version="1.0" encoding="UTF-8"?>
        <testsuite name="maint" tests="1" failures="0" errors="0" skipped="0" time="0.1">
          <testcase classname="t.M" name="test_maint" time="0.1"/>
        </testsuite>"""
        r = c.post(
            f"/api/projects/{self.project.id}/test-levels",
            data=json.dumps({"level": "maintainability", "xml": junit_xml}),
            content_type="application/json",
        )
        self.assertEqual(r.status_code, 201, r.content)
        self.assertEqual(r.json()["level_label"], "可维护性")
