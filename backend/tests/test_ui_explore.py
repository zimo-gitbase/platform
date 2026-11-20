"""UI 层探索式测试：生成器内容 + 端点契约。

覆盖：
- generate_ui_explore_ts：固定随机种子（LCG）/ 点击次数、危险文本与外部链接过滤、
  边界输入、pageerror/console error/requestfailed/5xx 采集、结束断言与宽松开关；
- POST /api/testcases/<id>/run-ui-explore：base_url 必填 400、仅 platform:web、
  服务未配置/不可达按 skipped 不建缺陷、成功时把生成的 spec 交给 ts_client；
- 失败只回证据，不自动建缺陷（探索式结果由人判断）。
"""
import json
import os
from unittest.mock import patch

from django.test import Client, SimpleTestCase
from django.test import TestCase as DjangoTestCase

from apps.codegen.services import (UI_EXPLORE_BOUNDARY_TEXTS, UI_EXPLORE_DANGER_WORDS,
                                   generate_ui_explore_ts)
from apps.defects.models import Defect
from apps.testcases.models import TestCase


class UiExploreGeneratorTest(SimpleTestCase):
    def test_seed_base_url_and_clicks_are_baked_in(self):
        spec = generate_ui_explore_ts("http://shop.test/", seed=7, clicks=3)
        assert "const SEED = Number(process.env.UI_EXPLORE_SEED ?? 7);" in spec
        assert "const CLICKS = Number(process.env.UI_EXPLORE_CLICKS ?? 3);" in spec
        assert '"http://shop.test/"' in spec
        assert "const BASE_URL = process.env.BASE_URL || " in spec
        assert "import { test, expect, type Locator, type Page } from '@playwright/test';" in spec

    def test_positional_call_matches_signature(self):
        spec = generate_ui_explore_ts("http://127.0.0.1:8000", 11, 4)
        assert "?? 11);" in spec
        assert "?? 4);" in spec

    def test_clicks_and_seed_are_clamped(self):
        high = generate_ui_explore_ts("http://x.test/", seed=1, clicks=999)
        assert "?? 50);" in high
        low = generate_ui_explore_ts("http://x.test/", seed=1, clicks=0)
        assert "?? 1);" in low
        bad = generate_ui_explore_ts("http://x.test/", seed="oops", clicks="nope")
        assert "?? 1);" in bad and "?? 10);" in bad

    def test_seeded_lcg_is_deterministic(self):
        spec = generate_ui_explore_ts("http://x.test/", seed=42, clicks=2)
        assert "function makeRng(seed: number)" in spec
        assert "Math.imul(state, 1664525)" in spec
        assert "1013904223" in spec
        assert "const rng = makeRng(SEED);" in spec

    def test_danger_words_and_external_links_filtered(self):
        spec = generate_ui_explore_ts("http://shop.test/", seed=1, clicks=2)
        for word in ("删除", "支付", "退出", "注销", "卸载", "清空"):
            assert word in spec
        assert "const DANGER_WORDS" in spec
        assert "hasDangerWord(" in spec
        assert "isExternalLink(" in spec
        assert "mailto:" in spec and "_blank" in spec
        assert "originOf(" in spec
        # 生成器与测试共用的词表一致
        assert set(UI_EXPLORE_DANGER_WORDS) >= {"删除", "支付", "退出", "注销", "卸载", "清空"}

    def test_boundary_texts_present(self):
        spec = generate_ui_explore_ts("http://shop.test/", seed=1, clicks=2)
        assert "'A'.repeat(512)" in spec
        assert "<script>alert(1)</script>" in spec
        assert "DROP TABLE" in spec
        assert "'%00%0d%0a'" in spec
        assert "await field.fill(text" in spec
        assert any("A" * 512 == item for item in UI_EXPLORE_BOUNDARY_TEXTS)

    def test_page_error_assertions_and_lenient_switch(self):
        spec = generate_ui_explore_ts("http://shop.test/", seed=1, clicks=2)
        assert "page.on('pageerror'" in spec
        assert "page.on('console'" in spec
        assert "page.on('requestfailed'" in spec
        assert "resp.status() >= 500" in spec
        assert "expect(evidence.page_errors" in spec
        assert "expect(evidence.server_errors" in spec
        assert "expect(evidence.request_failures" in spec
        assert "UI_EXPLORE_STRICT" in spec
        assert "if (!STRICT) return;" in spec
        assert "ui-explore-evidence" in spec


class UiExploreEndpointTest(DjangoTestCase):
    def setUp(self):
        self._saved_env = os.environ.pop("EXECUTOR_TS_URL", None)
        self.client = Client()
        resp = self.client.post("/api/projects/", data=json.dumps({"name": "UI探索项目", "key": "UEXP"}),
                                content_type="application/json")
        self.project_id = resp.json()["id"]
        self.web_case_id = self._create_case("platform:web")

    def tearDown(self):
        os.environ.pop("EXECUTOR_TS_URL", None)
        if self._saved_env is not None:
            os.environ["EXECUTOR_TS_URL"] = self._saved_env

    def post(self, url, payload):
        return self.client.post(url, data=json.dumps(payload), content_type="application/json")

    def _create_case(self, tag):
        resp = self.post(f"/api/projects/{self.project_id}/testcases/",
                         {"title": "登录页探索", "kind": "ui"})
        case_id = resp.json()["id"]
        case = TestCase.objects.get(id=case_id)
        case.tags = [tag]
        case.save(update_fields=["tags"])
        return case_id

    def _url(self, case_id=None):
        return f"/api/testcases/{case_id or self.web_case_id}/run-ui-explore"

    def test_missing_base_url_is_400(self):
        resp = self.post(self._url(), {"clicks": 3})
        assert resp.status_code == 400
        assert "base_url" in resp.json()["error"]

    def test_non_web_case_is_rejected(self):
        app_case_id = self._create_case("platform:app")
        resp = self.post(self._url(app_case_id), {"base_url": "http://shop.test/"})
        assert resp.status_code == 400
        assert "platform:web" in resp.json()["error"]

    def test_without_executor_is_skipped_and_no_defect(self):
        resp = self.post(self._url(), {"base_url": "http://shop.test/", "seed": 3, "clicks": 5})
        body = resp.json()
        assert body["status"] == "skipped"
        assert body["skipped"] is True
        assert body["errors"] == []
        assert "环境跳过" in body["output"]
        assert body["engine"] == "playwright-ts"
        assert Defect.objects.count() == 0

    def test_unreachable_executor_is_skipped(self):
        # 指向一个必然连不上的地址：ts_client 内部捕获连接异常 -> skipped
        os.environ["EXECUTOR_TS_URL"] = "http://127.0.0.1:1"
        resp = self.post(self._url(), {"base_url": "http://shop.test/"})
        body = resp.json()
        assert body["status"] == "skipped"
        assert Defect.objects.count() == 0

    def test_success_hands_generated_spec_to_ts_client(self):
        outcome = {"passed": True, "skipped": False, "exit_code": 0, "engine": "playwright-ts",
                   "output": "1 passed\n[ui-explore] seed=5 clicks=3 pageerror=0 5xx=0 requestfailed=0",
                   "tests": [{"title": "UI 探索式测试", "status": "passed", "error": ""}]}
        with patch("apps.executions.ts_client.run_ts_spec", return_value=outcome) as fake:
            resp = self.post(self._url(), {"base_url": "http://shop.test/", "seed": 5, "clicks": 3})
        body = resp.json()
        assert body["status"] == "passed"
        assert body["engine"] == "playwright-ts"
        assert body["seed"] == 5 and body["clicks"] == 3
        assert any("seed=5" in e for e in body["errors"])  # 证据摘要随 errors 返回
        spec = fake.call_args.args[0]
        assert "const SEED = Number(process.env.UI_EXPLORE_SEED ?? 5);" in spec
        assert "const CLICKS = Number(process.env.UI_EXPLORE_CLICKS ?? 3);" in spec
        assert '"http://shop.test/"' in spec
        assert fake.call_args.kwargs.get("base_url") == "http://shop.test/"

    def test_failure_returns_errors_without_defect(self):
        outcome = {"passed": False, "skipped": False, "exit_code": 1, "engine": "playwright-ts",
                   "output": "1 failed\n[ui-explore] pageerror=1",
                   "tests": [{"title": "UI 探索式测试", "status": "failed",
                              "error": "页面存在未捕获异常：pageerror: boom"}]}
        with patch("apps.executions.ts_client.run_ts_spec", return_value=outcome):
            resp = self.post(self._url(), {"base_url": "http://shop.test/"})
        body = resp.json()
        assert body["status"] == "failed"
        assert any("pageerror: boom" in e for e in body["errors"])
        assert Defect.objects.count() == 0

    def test_clicks_are_clamped(self):
        outcome = {"passed": True, "skipped": False, "exit_code": 0, "engine": "playwright-ts",
                   "output": "1 passed", "tests": []}
        with patch("apps.executions.ts_client.run_ts_spec", return_value=outcome) as fake:
            resp = self.post(self._url(), {"base_url": "http://shop.test/", "seed": 2, "clicks": 999})
        assert resp.json()["clicks"] == 50
        assert "?? 50);" in fake.call_args.args[0]
