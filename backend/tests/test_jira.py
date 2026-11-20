"""Jira 缺陷同步（生产化缺口 18）：本地假 HTTP 服务验证 push / pull / dry-run / 错误处理。

不依赖真实 Jira、不联网：std-lib http.server 起在 127.0.0.1 随机端口，
通过环境变量把 JIRA_URL 指过去，验证的是真实 requests 发出的 HTTP 行为。
"""
import base64
import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import StringIO
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import SimpleTestCase, TestCase

from apps.defects.jira import (
    JiraClient,
    JiraConfig,
    JiraConfigError,
    JiraError,
    adf_doc,
    map_status,
)
from apps.defects.models import Defect, DefectVersion
from apps.projects.models import Project

JIRA_PROJECT = "PLAT"
ENV_KEYS = ("JIRA_URL", "JIRA_EMAIL", "JIRA_API_TOKEN", "JIRA_PROJECT_KEY",
            "JIRA_ISSUE_TYPE", "JIRA_TIMEOUT", "JIRA_VERIFY_SSL")


class _FakeJiraHandler(BaseHTTPRequestHandler):
    """极简 Jira：POST /rest/api/3/issue 建单，POST /rest/api/3/search 搜索。"""

    def log_message(self, fmt, *args):  # 静默，避免测试输出被访问日志淹没
        return

    def _send(self, code: int, payload: dict) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):  # noqa: N802
        length = int(self.headers.get("Content-Length") or 0)
        try:
            payload = json.loads(self.rfile.read(length) or b"{}")
        except json.JSONDecodeError:
            payload = {}
        srv = self.server
        srv.requests.append({"path": self.path, "payload": payload,
                             "auth": self.headers.get("Authorization")})
        if self.path == "/rest/api/3/issue":
            fields = payload.get("fields") or {}
            if srv.fail_all or "FAIL" in (fields.get("summary") or ""):
                self._send(500, {"errorMessages": ["boom"]})
                return
            key = f"{JIRA_PROJECT}-{len(srv.created) + 1}"
            srv.created.append(payload)
            self._send(201, {"id": str(len(srv.created)), "key": key})
            return
        if self.path.startswith("/rest/api/3/search"):
            if srv.fail_search:
                self._send(503, {"errorMessages": ["search down"]})
                return
            self._send(200, {"issues": srv.issues, "startAt": 0,
                             "total": len(srv.issues), "maxResults": 100})
            return
        self._send(404, {"errorMessages": ["not found"]})

    def do_GET(self):  # noqa: N802
        self._send(405, {"errorMessages": ["method not allowed"]})


class _JiraServerMixin:
    """共用：起假 Jira、准备用户/项目、组装环境变量与调用命令。"""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), _FakeJiraHandler)
        cls.server.daemon_threads = True
        cls.server.created = []
        cls.server.requests = []
        cls.server.issues = []
        cls.server.fail_all = False
        cls.server.fail_search = False
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base_url = f"http://127.0.0.1:{cls.server.server_address[1]}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=5)
        super().tearDownClass()

    def setUp(self):
        self.server.created.clear()
        self.server.requests.clear()
        self.server.issues = []
        self.server.fail_all = False
        self.server.fail_search = False
        self.user = get_user_model().objects.create_user("jira", password="x")
        self.project = Project.objects.create(name="Jira 同步", key=JIRA_PROJECT, owner=self.user)
        self.other = Project.objects.create(name="别的项目", key="OTHER", owner=self.user)

    # ---- 工具 ----
    def _env(self, **over) -> dict:
        env = {"JIRA_URL": self.base_url, "JIRA_EMAIL": "qa@example.com",
               "JIRA_API_TOKEN": "secret-token", "JIRA_PROJECT_KEY": JIRA_PROJECT,
               "JIRA_ISSUE_TYPE": "Bug"}
        env.update(over)
        return env

    def _call(self, env=None, **options):
        out, err = StringIO(), StringIO()
        with mock.patch.dict(os.environ, env if env is not None else self._env()):
            call_command("sync_jira", "--project", self.project.key,
                         stdout=out, stderr=err, json=True, **options)
        text = out.getvalue()
        parsed = None
        for line in reversed(text.splitlines()):
            if line.startswith("{"):
                parsed = json.loads(line)
                break
        return parsed, text, err.getvalue()

    def _defect(self, code, title="缺陷", *, project=None, status="new", external_id="",
                external_system="", description=None) -> Defect:
        project = project or self.project
        defect = Defect.objects.create(project=project, code=code, title=title,
                                       severity="major", status=status,
                                       external_id=external_id,
                                       external_system=external_system)
        if description is not None:
            DefectVersion.objects.create(defect=defect, version_no=1, description=description,
                                         reproduce_steps=["打开页面", "点击提交"],
                                         status_snapshot="new", created_by=self.user)
        return defect

    @staticmethod
    def _issue(key, status_name, summary="远端问题"):
        return {"key": key, "fields": {"summary": summary, "status": {"name": status_name}}}


class PushTest(_JiraServerMixin, TestCase):
    def test_push_creates_issue_and_writes_external_id(self):
        target = self._defect("BUG-001", "登录按钮无响应", description="点击登录无任何反应，控制台 500")
        done = self._defect("BUG-002", "已经同步过", external_id="PLAT-9", external_system="jira")
        closed = self._defect("BUG-003", "已关闭不推", status="closed")
        for defect in (target, done, closed):
            if defect.code == "BUG-001":
                DefectVersion.objects.create(defect=defect, version_no=2,
                                             description="补充：仅 iOS 复现",
                                             reproduce_steps=["iOS 打开首页", "点登录"],
                                             status_snapshot="new", created_by=self.user)

        result, out, err = self._call(direction="push")

        self.assertEqual(result["push"]["created"], 1, out + err)
        self.assertEqual(result["push"]["candidate"], 1)
        self.assertEqual(len(self.server.created), 1)
        payload = self.server.created[0]["fields"]
        self.assertEqual(payload["project"], {"key": JIRA_PROJECT})
        self.assertEqual(payload["issuetype"], {"name": "Bug"})
        self.assertIn("BUG-001", payload["summary"])
        # 描述取最新 DefectVersion（v2），并带复现步骤
        self.assertEqual(payload["description"]["type"], "doc")
        text = json.dumps(payload["description"], ensure_ascii=False)
        self.assertIn("仅 iOS 复现", text)
        self.assertIn("iOS 打开首页", text)
        self.assertNotIn("点击登录无任何反应", text)
        # Basic Auth 用 JIRA_EMAIL:JIRA_API_TOKEN
        auth = self.server.requests[0]["auth"]
        decoded = base64.b64decode(auth.split(" ")[1]).decode()
        self.assertEqual(decoded, "qa@example.com:secret-token")

        target.refresh_from_db()
        self.assertEqual(target.external_system, "jira")
        self.assertRegex(target.external_id, r"^PLAT-\d+$")
        self.assertEqual(done.external_id, "PLAT-9")
        self.assertEqual(closed.external_id, "")
        self.assertEqual(closed.external_system, "")

    def test_http_failure_does_not_stop_other_pushes(self):
        first = self._defect("BUG-010", "第一条")
        broken = self._defect("BUG-011", "FAIL 远端必炸")
        last = self._defect("BUG-012", "第三条")

        result, out, err = self._call(direction="push")

        self.assertEqual(result["push"]["candidate"], 3)
        self.assertEqual(result["push"]["created"], 2)
        self.assertEqual(result["push"]["failed"], 1)
        self.assertEqual(len(result["errors"]), 1)
        self.assertEqual(result["errors"][0]["code"], "BUG-011")
        self.assertIn("500", err)
        self.assertIn("错误 1 条", err)
        for defect, synced in ((first, True), (broken, False), (last, True)):
            defect.refresh_from_db()
            self.assertEqual(bool(defect.external_id), synced, defect.code)
            self.assertEqual(defect.external_system, "jira" if synced else "")
        self.assertEqual(len(self.server.created), 2)


class PullTest(_JiraServerMixin, TestCase):
    def test_pull_maps_status_and_protects_final_states(self):
        todo = self._defect("BUG-101", "待办", status="new", external_id="PLAT-101")
        assigned = self._defect("BUG-102", "指派", status="assigned", external_id="PLAT-102")
        fixing = self._defect("BUG-103", "修复中", status="fixing", external_id="PLAT-103")
        fixed = self._defect("BUG-104", "已修复", status="fixed", external_id="PLAT-104",
                            description="已修复说明")
        closed_local = self._defect("BUG-105", "本地已关闭", status="closed", external_id="PLAT-105")
        verified_local = self._defect("BUG-106", "本地已验证", status="verified",
                                      external_id="PLAT-106")
        blocked = self._defect("BUG-107", "未知状态", status="new", external_id="PLAT-107")
        foreign = self._defect("BUG-108", "别的项目同号", status="new",
                               external_id="PLAT-102", project=self.other)

        self.server.issues = [
            self._issue("PLAT-101", "To Do"),
            self._issue("PLAT-102", "In Progress"),
            self._issue("PLAT-103", "Done"),
            self._issue("PLAT-104", "Closed"),
            self._issue("PLAT-105", "In Progress"),  # 本地 closed：必须跳过
            self._issue("PLAT-106", "Done"),         # 本地 verified：必须跳过
            self._issue("PLAT-107", "Blocked"),      # 无法识别
            self._issue("PLAT-999", "In Progress"),  # 本地未关联
        ]

        result, out, err = self._call(direction="pull")

        pull = result["pull"]
        self.assertEqual(pull["found"], 8)
        self.assertEqual(pull["updated"], 3, out + err)   # 102/103/104
        self.assertEqual(pull["unchanged"], 1)            # 101 To Do → new
        self.assertEqual(pull["skipped"], 2)              # 105 closed, 106 verified
        self.assertEqual(pull["unknown"], 1)              # 107
        self.assertEqual(pull["orphan"], 1)               # 999

        statuses = {d.code: d.status for d in
                    Defect.objects.filter(project=self.project).order_by("code")}
        self.assertEqual(statuses["BUG-101"], "new")      # To Do → new（未变）
        self.assertEqual(statuses["BUG-102"], "fixing")   # In Progress → fixing
        self.assertEqual(statuses["BUG-103"], "fixed")    # Done → fixed
        self.assertEqual(statuses["BUG-104"], "closed")   # Closed → closed
        self.assertEqual(statuses["BUG-105"], "closed")   # 受保护
        self.assertEqual(statuses["BUG-106"], "verified")  # 受保护
        self.assertEqual(statuses["BUG-107"], "new")      # 未知状态不动
        foreign.refresh_from_db()
        self.assertEqual(foreign.status, "new")           # 只动本项目

        # 状态快照随变更落库
        snapshot = DefectVersion.objects.filter(defect=fixed).order_by("-version_no").first()
        self.assertEqual(snapshot.status_snapshot, "closed")
        self.assertIn("PLAT-104", snapshot.change_note)
        self.assertEqual(DefectVersion.objects.filter(defect=fixed).count(), 2)
        self.assertEqual(DefectVersion.objects.filter(defect=closed_local).count(), 0)
        # JQL 默认 7 天
        self.assertEqual(self.server.requests[0]["payload"]["jql"],
                         f"project={JIRA_PROJECT} AND updated >= -7d")

    def test_pull_custom_jql_and_no_snapshot(self):
        defect = self._defect("BUG-201", "自定义 JQL", status="new", external_id="PLAT-201")
        DefectVersion.objects.create(defect=defect, version_no=1, description="初版",
                                     reproduce_steps=[], status_snapshot="new")
        self.server.issues = [self._issue("PLAT-201", "In Progress")]

        result, _, _ = self._call(direction="pull", jql="project=PLAT AND label=qa",
                                  days=3, no_snapshot=True)

        self.assertEqual(result["pull"]["updated"], 1)
        self.assertEqual(self.server.requests[0]["payload"]["jql"], "project=PLAT AND label=qa")
        defect.refresh_from_db()
        self.assertEqual(defect.status, "fixing")
        self.assertEqual(defect.current_version, 1)                 # 不做快照就不升版本
        self.assertEqual(DefectVersion.objects.filter(defect=defect).count(), 1)

    def test_pull_search_failure_is_reported_not_raised(self):
        self._defect("BUG-301", "搜索挂了", external_id="PLAT-301")
        self.server.fail_search = True

        result, out, err = self._call(direction="pull")

        self.assertEqual(result["pull"]["updated"], 0)
        self.assertEqual(len(result["errors"]), 1)
        self.assertIn("503", err)
        self.assertIn("pull：远程 0", out)


class DryRunTest(_JiraServerMixin, TestCase):
    def test_dry_run_prints_without_writing_or_network(self):
        target = self._defect("BUG-401", "等待建单", description="dry-run 用例")
        self._defect("BUG-402", "已同步", external_id="PLAT-1", external_system="jira")
        self.server.issues = [self._issue("PLAT-1", "Done")]

        result, out, _err = self._call(direction="both", dry_run=True)

        self.assertEqual(self.server.requests, [])            # 不联网
        self.assertEqual(result["push"]["planned"], 1)
        self.assertEqual(result["push"]["created"], 0)
        self.assertEqual(result["pull"]["found"], 0)
        self.assertIn("[dry-run]", out)
        self.assertIn("BUG-401", out)
        self.assertIn(f"project={JIRA_PROJECT}", out)
        target.refresh_from_db()
        self.assertEqual(target.external_id, "")
        self.assertEqual(target.external_system, "")
        # 已同步的缺陷不会被 pull 改动（dry-run 不写库）
        synced = Defect.objects.get(code="BUG-402")
        self.assertEqual(synced.status, "new")


class ConfigTest(_JiraServerMixin, TestCase):
    def test_missing_config_raises_command_error(self):
        blank = {key: "" for key in ENV_KEYS}
        with self.assertRaises(CommandError) as ctx:
            self._call(env=blank, direction="push")
        self.assertIn("缺少 Jira 配置", str(ctx.exception))
        self.assertIn("JIRA_URL", str(ctx.exception))

    def test_unknown_project_raises(self):
        out, err = StringIO(), StringIO()
        with mock.patch.dict(os.environ, self._env()):
            with self.assertRaises(CommandError):
                call_command("sync_jira", "--project", "NOPE", stdout=out, stderr=err)


class JiraUnitTest(SimpleTestCase):
    def test_status_mapping_table(self):
        cases = {"To Do": "new", "In Progress": "fixing", "Done": "fixed",
                 "Closed": "closed", "Verified": "verified", "Reopened": "reopened",
                 "In Review": "fixing", "Done (Deployed)": "fixed", "  to do ": "new",
                 "blocked": None, "": None, "???": None}
        for raw, expected in cases.items():
            self.assertEqual(map_status(raw), expected, raw)

    def test_config_from_env_and_mask(self):
        config = JiraConfig.from_env({
            "JIRA_URL": "https://x.atlassian.net/", "JIRA_EMAIL": "a@b.c",
            "JIRA_API_TOKEN": "tok", "JIRA_PROJECT_KEY": "PLAT"})
        self.assertEqual(config.url, "https://x.atlassian.net")
        self.assertEqual(config.issue_type, "Bug")
        self.assertEqual(config.timeout, 20)
        self.assertTrue(config.verify_ssl)
        self.assertEqual(config.api_base, "https://x.atlassian.net/rest/api/3")
        self.assertEqual(config.masked()["api_token"], "***")
        with self.assertRaises(JiraConfigError):
            JiraConfig.from_env({"JIRA_URL": "https://x"})

    def test_adf_doc_for_cloud_v3(self):
        doc = adf_doc("第一行\n\n第二行")
        self.assertEqual(doc["type"], "doc")
        self.assertEqual(len(doc["content"]), 2)
        self.assertEqual(doc["content"][1]["content"][0]["text"], "第二行")
        self.assertEqual(adf_doc("")["content"][0]["content"][0]["text"], "-")

    def test_client_raises_jira_error_on_http_error(self):
        config = JiraConfig("http://127.0.0.1:1", "e", "t", "PLAT", timeout=2)
        client = JiraClient(config)
        try:
            with self.assertRaises(JiraError):
                client.create_issue(summary="x")
        finally:
            client.close()
