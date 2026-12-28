"""从被测对象生成需求：盘点、证据校验、覆盖核对、落库与接口权限。"""
import json
import os
import re
import tempfile
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase

from apps.aimaster.platform_tools import _project_base_dir, analyze_codebase
from apps.projects.models import Project
from apps.requirements_mgmt import reverse, reverse_scan
from apps.requirements_mgmt.models import ProjectCodeSource, Requirement, RequirementDocument, RequirementReverseJob
from apps.requirements_mgmt.repo_sources import resolve_evidence_file

SERVER = """import http from 'node:http';
http.createServer((req, res) => {
  const u = new URL(req.url, 'http://x');
  if (req.method === 'POST' && u.pathname === '/api/orders') {
    if (qty > 99) return fail(422, '数量不能超过 99');
    return save('orders');
  }
  if (u.pathname === '/api/coupons') {
    return list('coupons');
  }
});
"""
PAGE = """<html><head><title>下单</title><style>
.a { color: red }
</style></head><body>
<button onclick="submitOrder()">提交订单</button>
<script>
function submitOrder() { return fetch('/api/orders', { method: 'POST' }); }
</script></body></html>
"""
SQL = "create table orders (id int, qty int);\n"
LONG = "使用者为买家，从下单页点击提交订单进入。系统校验数量字段，通过后写入数据并返回成功结果，页面显示提示。" * 4


def _write(root, rel, text):
    path = os.path.join(root, rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


def _requirement(title, detail, fact_ids, line, **extra):
    return {"module": "订单", "title": title, "content": LONG + detail,
            "acceptance_criteria": "Given 已登录\nWhen 提交订单 " + detail + "\nThen 返回对应结果并显示提示信息",
            "fact_ids": fact_ids, "evidences": [{"file_path": "server.mjs", "line_number": line}],
            "confidence": "high", **extra}


def fake_llm(system, text, timeout=0):
    if system == reverse.EXTRACT_SYSTEM:
        return [
            {"module": "订单", "feature": "提交订单", "trigger": "/api/orders", "errors": ["返回 422「数量不能超过 99」"],
             "evidences": [{"file_path": "server.mjs", "line_number": 5}]},
            {"module": "订单", "feature": "编造的行为", "evidences": [{"file_path": "server.mjs", "line_number": 999}]},
        ]
    if system == reverse.WRITE_SYSTEM:
        return [
            _requirement("提交订单", "调用 /api/orders 写入 orders 表，超限返回 422「数量不能超过 99」，见 index.html", ["F1"], 5),
            _requirement("无证据需求", "x", ["F1"], 999),
        ]
    missing = json.loads(text)["missing"]
    return [_requirement("查询优惠券", "调用 /api/coupons", [], 8)] if any(
        m.get("name") == "/api/coupons" for m in missing) else []


class ReverseRequirementsTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("rev", password="x")
        self.project = Project.objects.create(name="逆向", key="REV", owner=self.user)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = tmp.name
        _write(self.root, "server.mjs", SERVER)
        _write(self.root, "index.html", PAGE)
        _write(self.root, "schema.sql", SQL)
        _write(self.root, "app/www/index.html", PAGE)
        _write(self.root, "tests/mock.js", "if (u.pathname === '/api/only-in-test') {}")

    def _run(self, **kw):
        with patch("apps.core.llm.chat_json", side_effect=fake_llm):
            return reverse.start_job(self.project, code_path=self.root, user=self.user, background=False, **kw)

    def _post(self, user, url, body):
        login = self.client.post("/api/auth/login", json.dumps({"username": user.username, "password": "x"}),
                                 content_type="application/json").json()
        token = login.get("token") or login["data"]["token"]
        return self.client.post(url, body, content_type="application/json", HTTP_AUTHORIZATION=f"Bearer {token}")

    def test_inventory_links_frontend_backend_and_table(self):
        data = reverse_scan.build_inventory(self.root)
        items = {i["name"]: i for i in data["items"]}
        self.assertEqual(items["/api/orders"]["locations"], ["server.mjs:4"])
        self.assertEqual(items["/api/orders"]["callers"], ["index.html:6"])
        self.assertEqual(items["orders"]["columns"], ["id", "qty"])
        self.assertNotIn("/api/only-in-test", items)
        self.assertEqual([s["file"] for s in data["skipped"]], ["app/www/index.html"])

    def test_chunks_keep_every_line_with_real_numbers(self):
        text = "\n".join(f"line_{i} = {i}" for i in range(1, 501))
        pieces = reverse_scan.chunks([{"file": "a.py", "text": text}, {"file": "b.py", "text": "x = 1"}], size=900)
        rows = [r for c in pieces for p in c["parts"] for r in p["text"].split("\n") if p["file"] == "a.py"]
        self.assertEqual(rows, [f"{i}: line_{i} = {i}" for i in range(1, 501)])
        self.assertTrue(all(sum(len(p["text"]) for p in c["parts"]) <= 1000 for c in pieces))
        halves = reverse_scan.split_chunk(pieces[0])
        self.assertEqual("\n".join(p["text"] for h in halves for p in h["parts"]), pieces[0]["parts"][0]["text"])

    def test_generates_fills_gap_and_rejects_fabricated_evidence(self):
        job = self._run()
        self.assertEqual(job.status, "done", job.error)
        titles = set(Requirement.objects.filter(project=self.project).values_list("title", flat=True))
        self.assertEqual(titles, {"[订单] 提交订单", "[订单] 查询优惠券"})
        cov = job.result["coverage"]
        self.assertEqual(cov["by_kind"]["api"], {"total": 2, "covered": 2})
        self.assertEqual(cov["by_kind"]["behavior"], {"total": 1, "covered": 1})
        evidence = Requirement.objects.get(title="[订单] 提交订单").versions.get().evidences.get()
        self.assertIn("数量不能超过 99", evidence.snippet)
        self.assertTrue(evidence.content_hash)

    def test_generation_and_gap_filling_do_not_receive_historical_titles(self):
        marker = "history-sentinel-784"
        Requirement.objects.create(project=self.project,title=marker,code="REQ-001")
        calls = []
        def capture(system, text, **options):
            calls.append((system,text))
            return fake_llm(system, text, **options)
        with patch("apps.core.llm.chat_json", side_effect=capture):
            job = reverse.start_job(self.project, code_path=self.root, user=self.user, background=False)
        self.assertEqual(job.status,"done",job.error)
        self.assertTrue({reverse.WRITE_SYSTEM, reverse.GAP_SYSTEM}.issubset({system for system,_ in calls}))
        self.assertNotIn(marker,str(calls))
        self.assertNotIn("existing_titles",str(calls))
        self.assertEqual(job.result["created"],2)

    def test_rerun_skips_or_upgrades_existing(self):
        self._run()
        self.assertEqual(self._run().result["created"], 0)
        job = self._run(upgrade_existing=True)
        self.assertEqual(job.result["upgraded"], 2)
        req = Requirement.objects.get(title="[订单] 提交订单")
        self.assertEqual((req.current_version, req.versions.count()), (2, 2))
        self.assertTrue(req.versions.get(version_no=2).evidences.exists())

    def test_behavior_claim_without_details_is_not_covered(self):
        fact = {"id": "F1", "kind": "behavior", "tokens": ["422", "数量不能超过 99"]}
        self.assertEqual(reverse_scan.coverage([fact], [{"fact_ids": ["F1"], "content": "处理异常"}])["covered"], 0)

    def test_model_failure_writes_nothing(self):
        with patch("apps.core.llm.chat_json", return_value=None):
            job = reverse.start_job(self.project, code_path=self.root, background=False)
        self.assertEqual(job.status, "failed")
        self.assertFalse(RequirementDocument.objects.filter(project=self.project).exists())

    def test_never_falls_back_to_platform_source(self):
        with patch.dict(os.environ):
            os.environ.pop("PROJECT_BASE_DIR", None)
            self.assertEqual(_project_base_dir(self.project), "")
            self.assertFalse(analyze_codebase(self.project.id)["ok"])
        RequirementReverseJob.objects.create(project=self.project, code_path=self.root, status="done")
        scans = {s["scan_type"]: s["inventory"] for s in analyze_codebase(self.project.id)["scans"]}
        self.assertTrue(re.search("/api/orders", str(scans["route"])))

    def test_shares_source_config_with_repo_sources(self):
        with patch.dict(os.environ):
            os.environ.pop("PROJECT_BASE_DIR", None)
            self.assertIsNone(resolve_evidence_file(self.project, "manage.py"))
            job = RequirementReverseJob.objects.create(project=self.project, code_path=self.root, status="done")
            self.assertEqual(resolve_evidence_file(self.project, "server.mjs").name, "server.mjs")
            job.delete()
            ProjectCodeSource.objects.create(project=self.project, source_type="local", local_path=self.root)
            self.assertEqual(os.path.realpath(_project_base_dir(self.project)), os.path.realpath(self.root))

    def test_api_requires_write_permission(self):
        url = f"/api/projects/{self.project.id}/requirements/reverse-jobs"
        viewer = get_user_model().objects.create_user("viewer", password="x")
        self.project.members.create(user=viewer, role="viewer")
        body = json.dumps({"code_path": self.root})
        with patch("apps.core.llm.configured", return_value=True), \
                patch("apps.requirements_mgmt.reverse.threading.Thread") as thread:
            self.assertEqual(self._post(viewer, url, body).status_code, 403)
            self.assertEqual(self._post(self.user, url, body).status_code, 201)
            self.assertEqual(self._post(self.user, url, body).status_code, 409)
        self.assertEqual(thread.call_count, 1)
        job = RequirementReverseJob.objects.get()
        self.assertEqual(self._post(self.user, f"{url}/{job.id}/cancel", "{}").status_code, 200)
        job.refresh_from_db()
        self.assertEqual(job.status, "cancelled")
