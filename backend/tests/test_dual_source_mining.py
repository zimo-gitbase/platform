"""多栈双源需求挖掘系统：安全对抗、跨技术栈映证、10x 确定性/幂等性与证据防误报测试。"""
from __future__ import annotations

import hashlib
import json
import os
import tempfile
from pathlib import Path
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.db import connection
from django.test import Client, TestCase

from apps.aimaster.platform_tools import detect_requirement_drift, review_requirement_spec
from apps.core.models import ApiToken
from apps.projects.models import Project, ProjectMember
from apps.requirements_mgmt.cross_verify import build_cross_verification, cluster_modules, normalize_endpoint_path
from apps.requirements_mgmt.mining_service import apply_mining_run, execute_mining_pipeline
from apps.requirements_mgmt.models import (
    ProjectCodeSource,
    Requirement,
    RequirementClarification,
    RequirementDocument,
    RequirementEvidence,
    RequirementMiningRun,
    RequirementReviewIssue,
    RequirementVersion,
)
from apps.requirements_mgmt.prd_engine import synthesize_requirements
from apps.requirements_mgmt.repo_sources import (
    _run_git_with_token,
    mask_token,
    scrub_secret,
    validate_and_sanitize_github_url,
    validate_branch,
    validate_local_path,
    validate_subpath,
)
from apps.requirements_mgmt.static_scanner import scan_repository


def _make_auth_headers(user, token_str: str) -> dict[str, str]:
    key_hash = hashlib.sha256(token_str.encode("utf-8")).hexdigest()
    ApiToken.objects.create(user=user, key_hash=key_hash, name="test")
    return {"HTTP_AUTHORIZATION": f"Bearer {token_str}"}


class RepoSourceSecurityTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("owner-sec", password="pw")
        self.viewer = get_user_model().objects.create_user("viewer-sec", password="pw")
        self.project = Project.objects.create(name="安全测试项目", key="SECMINE", owner=self.user)
        ProjectMember.objects.create(project=self.project, user=self.viewer, role="viewer")

    def test_github_url_adversarial_inputs(self):
        bad_urls = [
            "",
            "file:///etc/passwd",
            "ext::sh -c id",
            "--upload-pack=evil",
            "http://github.com/owner/repo",
            "https://localhost/owner/repo",
            "https://127.0.0.1/owner/repo",
            "https://169.254.169.254/latest/meta-data",
            "https://github.com/onlyowner",
            "https://github.com/owner/../evil",
            "https://github.com/owner/repo\x00.git",
        ]
        for url in bad_urls:
            clean, err = validate_and_sanitize_github_url(url)
            self.assertEqual(clean, "", f"应拒绝非法地址: {url!r}")
            self.assertTrue(err, f"缺少错误说明: {url!r}")

        # 合法 HTTPS 与嵌入式凭据剥离
        clean, err = validate_and_sanitize_github_url("https://user:ghp_secret123@github.com/acme/webapp")
        self.assertEqual(err, "")
        self.assertEqual(clean, "https://github.com/acme/webapp.git")
        self.assertNotIn("ghp_secret123", clean)

        # SSH 简写规范化
        clean_ssh, err_ssh = validate_and_sanitize_github_url("git@github.com:acme/private-api.git")
        self.assertEqual(err_ssh, "")
        self.assertEqual(clean_ssh, "https://github.com/acme/private-api.git")

    def test_branch_subpath_and_local_path_validation(self):
        for bad in ["-main", "main..dev", "bad branch", "a;rm -rf /"]:
            _, err = validate_branch(bad)
            self.assertTrue(err, f"应拒绝非法分支: {bad!r}")
        for bad_sp in ["../etc", "a/../../b", "bad\x00path"]:
            _, err = validate_subpath(bad_sp)
            self.assertTrue(err, f"应拒绝非法子目录: {bad_sp!r}")
        _, err_missing = validate_local_path("/nonexistent/path/xyz_999")
        self.assertTrue(err_missing)
        _, err_nul = validate_local_path("/tmp/a\x00b")
        self.assertTrue(err_nul)

    def test_private_token_encrypted_at_rest_and_never_exposed(self):
        secret = "ghp_SUPERSECRETTOKEN987654321"
        src = ProjectCodeSource.objects.create(
            project=self.project,
            name="私有后端",
            role="backend",
            source_type="github",
            repo_url="https://github.com/acme/secret-be.git",
            access_token=secret,
        )
        # 直接查 DB 原始列，确保落库是 Fernet 密文而非明文
        with connection.cursor() as cur:
            cur.execute("SELECT access_token FROM requirements_mgmt_projectcodesource WHERE id = %s", [src.id])
            raw_db_val = cur.fetchone()[0]
        self.assertTrue(str(raw_db_val).startswith("enc:v1:"), raw_db_val)
        self.assertNotIn(secret, str(raw_db_val))

        # 脱敏与日志清洗
        self.assertNotIn("SUPERSECRET", mask_token(secret))
        self.assertNotIn(secret, scrub_secret(f"fatal: https://x:{secret}@github.com/acme/r.git denied", secret))

        # API 返回必须脱敏且只读用户被拒绝修改
        c_owner = Client()
        owner_hdr = _make_auth_headers(self.user, "tok-owner-123456")
        resp = c_owner.get(f"/api/projects/{self.project.id}/repo-sources", **owner_hdr)
        self.assertEqual(resp.status_code, 200)
        body = resp.content.decode("utf-8")
        self.assertNotIn(secret, body)
        self.assertTrue(resp.json()["sources"][0]["has_token"])

        # PATCH 传入脱敏占位符不得覆盖真实密文；clear_token=True 才清空
        patch_keep = c_owner.patch(
            f"/api/projects/{self.project.id}/repo-sources/{src.id}",
            data=json.dumps({"access_token": mask_token(secret), "branch": "main"}),
            content_type="application/json",
            **owner_hdr,
        )
        self.assertEqual(patch_keep.status_code, 200)
        src.refresh_from_db()
        self.assertEqual(src.access_token, secret)
        self.assertEqual(src.branch, "main")

        patch_clear = c_owner.patch(
            f"/api/projects/{self.project.id}/repo-sources/{src.id}",
            data=json.dumps({"access_token": "", "clear_token": True}),
            content_type="application/json",
            **owner_hdr,
        )
        self.assertEqual(patch_clear.status_code, 200)
        src.refresh_from_db()
        self.assertEqual(src.access_token, "")

        # 只读角色拒绝写操作
        c_viewer = Client()
        viewer_hdr = _make_auth_headers(self.viewer, "tok-viewer-123456")
        denied = c_viewer.post(
            f"/api/projects/{self.project.id}/repo-sources",
            data=json.dumps({"role": "backend", "source_type": "local", "local_path": "/tmp"}),
            content_type="application/json",
            **viewer_hdr,
        )
        self.assertEqual(denied.status_code, 403)

    def test_askpass_tempdir_always_cleaned_up(self):
        tmp_root = Path(tempfile.gettempdir())
        before = set(p.name for p in tmp_root.glob("pf-askpass-*"))
        _run_git_with_token(["--version"], token="ghp_dummy_never_used")
        after = set(p.name for p in tmp_root.glob("pf-askpass-*"))
        self.assertEqual(before, after, "GIT_ASKPASS 临时脚本目录未清理")

    def test_scanner_survives_malformed_and_empty_repos(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            # 空仓库
            empty = scan_repository(root, role="fullstack")
            self.assertEqual(empty["scanned_files"], 0)
            # 坏语法 JS / Python / HTML / 二进制伪装
            (root / "broken.js").write_text("function {{{ const = [; fetch('/api/ok'", encoding="utf-8")
            (root / "broken.py").write_text("def foo(:\n  class Broken\n", encoding="utf-8")
            (root / "binary.ts").write_bytes(b"\x00\xff\xfe\x80randombytes")
            (root / "empty.html").write_text("<html><script></script></html>", encoding="utf-8")
            res = scan_repository(root, role="fullstack")
            self.assertGreaterEqual(res["scanned_files"], 3)

    def test_llm_hallucination_guard_blocks_fake_endpoints(self):
        modules = [{
            "module": "订单管理",
            "file_count": 1,
            "endpoint_count": 1,
            "table_count": 0,
            "files": [],
            "tables": [],
            "endpoints": [{
                "path": "/api/orders",
                "status": "verified_fe_be",
                "confidence": "medium",
                "fe_methods": ["GET"],
                "be_methods": ["GET"],
                "rt_methods": [],
                "rt_statuses": [],
                "query_keys": [],
                "body_keys": [],
                "status_codes": [200],
                "implementations": [],
                "call_sites": [],
            }],
        }]
        drafts_base, _ = synthesize_requirements(modules, [], {}, use_llm=False)
        okey = drafts_base[0]["origin_key"]
        fake_llm_output = [{
            "origin_key": okey,
            "title": "幻觉润色标题",
            "content": "该需求调用了并不存在的 /api/secret-backdoor-delete 接口，用于悄悄删除所有订单数据" * 4,
            "acceptance_criteria": "WHEN 调用 /api/secret-backdoor-delete THEN THE SYSTEM SHALL 返回 200 并彻底删除数据。",
        }]
        with patch("apps.requirements_mgmt.prd_engine._llm_chat_json", return_value=fake_llm_output):
            drafts, mode = synthesize_requirements(modules, [], {}, use_llm=True)
        self.assertEqual(mode, "rule", "包含幻觉接口的 LLM 输出必须被反幻觉护栏拦截回退")
        self.assertNotIn("/api/secret-backdoor-delete", drafts[0]["content"])


class PolyglotCrossVerifyAndIdempotencyTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("poly-owner", password="pw")
        self.project = Project.objects.create(name="多栈双仓项目", key="POLY", owner=self.user)

    def _build_polyglot_repos(self, tmp: Path) -> tuple[Path, Path]:
        fe = tmp / "web-fe"
        be = tmp / "api-be"
        fe.mkdir()
        be.mkdir()

        # React/TSX 前端仓库
        (fe / "package.json").write_text(json.dumps({"dependencies": {"react": "^18.0.0", "vite": "^5.0.0"}}), encoding="utf-8")
        (fe / "src").mkdir()
        (fe / "src" / "orders.tsx").write_text(
            'export async function fetchOrders() {\n'
            '  return fetch("/api/orders/123");\n'
            '}\n'
            'export async function createOrder(data: any) {\n'
            '  return fetch("/api/orders", { method: "POST", body: JSON.stringify(data) });\n'
            '}\n'
            'export async function ghostCall() {\n'
            '  return fetch("/api/unimplemented", { method: "GET" });\n'
            '}\n'
            'export async function badMethod() {\n'
            '  return fetch("/api/health-check", { method: "DELETE" });\n'
            '}\n',
            encoding="utf-8",
        )
        (fe / "src" / "sync.ts").write_text(
            'export async function loadProfiles() {\n'
            '  return fetch(SUPABASE_URL + "/rest/v1/user_profiles");\n'
            '}\n',
            encoding="utf-8",
        )

        # 多语言后端仓库（FastAPI + Go Gin + SQL）
        (be / "requirements.txt").write_text("fastapi\npydantic\n", encoding="utf-8")
        (be / "orders_api.py").write_text(
            'from fastapi import APIRouter\n'
            'router = APIRouter()\n'
            '@router.get("/api/orders/{order_id}")\n'
            'def get_order(order_id: int):\n'
            '    return {"id": order_id, "status": "paid"}\n'
            '@router.post("/api/orders")\n'
            'def create_order(body: dict):\n'
            '    # validate required\n'
            '    return {"ok": True}\n'
            '@router.get("/api/internal-admin-job")\n'
            'def hidden_job():\n'
            '    return {"ok": True}\n',
            encoding="utf-8",
        )
        (be / "health.go").write_text(
            'package main\n'
            'func register(r *gin.Engine) {\n'
            '  r.GET("/api/health-check", handler)\n'
            '}\n',
            encoding="utf-8",
        )
        (be / "schema.sql").write_text(
            'CREATE TABLE IF NOT EXISTS user_profiles (\n'
            '  id uuid PRIMARY KEY,\n'
            '  display_name text NOT NULL\n'
            ');\n',
            encoding="utf-8",
        )
        (be / "test_orders.py").write_text(
            'def test_orders_create_and_fetch():\n'
            '    assert True\n',
            encoding="utf-8",
        )
        return fe, be

    def test_endpoint_normalization_edge_cases(self):
        self.assertEqual(normalize_endpoint_path("/api/orders/12345"), "/api/orders/{param}")
        self.assertEqual(normalize_endpoint_path("/api/orders/:id"), "/api/orders/{param}")
        self.assertEqual(normalize_endpoint_path("/api/orders/<int:id>"), "/api/orders/{param}")
        self.assertEqual(normalize_endpoint_path("/api/orders/[id]"), "/api/orders/{param}")
        self.assertEqual(normalize_endpoint_path("/api/video/BV1xx411c7mD"), "/api/video/{param}")
        self.assertEqual(normalize_endpoint_path("https://a.com/api/orders/42?x=1"), "/api/orders/{param}")
        self.assertEqual(normalize_endpoint_path("tauri://play_audio"), "tauri://play_audio")

    def test_polyglot_dual_repo_cross_verify_and_10x_idempotency(self):
        with tempfile.TemporaryDirectory() as td:
            fe, be = self._build_polyglot_repos(Path(td))
            ProjectCodeSource.objects.create(project=self.project, name="React前端", role="frontend", source_type="local", local_path=str(fe))
            ProjectCodeSource.objects.create(project=self.project, name="FastAPI+Go后端", role="backend", source_type="local", local_path=str(be))

            # 10x 聚类确定性验证
            g_fe = scan_repository(fe, role="frontend")
            g_be = scan_repository(be, role="backend")
            cross = build_cross_verification([g_fe, g_be], {
                "network": [{"method": "GET", "path": "/api/orders/999", "status": 200, "query_keys": [], "body_keys": [], "response_keys": ["id", "status"], "action_label": "查看订单"}],
                "probes": [{"path": "/api/orders/999", "status": 401, "auth_required": True}],
            })
            by_path = {ep["path"]: ep for ep in cross["endpoints"]}
            self.assertEqual(by_path["/api/orders/{param}"]["status"], "verified_triple")
            self.assertEqual(by_path["/api/orders"]["status"], "verified_fe_be")
            self.assertEqual(by_path["/api/unimplemented"]["status"], "frontend_only")
            self.assertEqual(by_path["/api/internal-admin-job"]["status"], "backend_only")
            self.assertEqual(by_path["/rest/v1/user_profiles"]["status"], "verified_fe_be")
            self.assertTrue(any(m["kind"] == "method_mismatch" and m["path"] == "/api/health-check" for m in cross["mismatches"]))

            baseline_modules = [m["module"] for m in cluster_modules([g_fe, g_be], cross)]
            for _ in range(9):
                again = [m["module"] for m in cluster_modules([g_fe, g_be], cross)]
                self.assertEqual(again, baseline_modules, "Louvain 模块聚类必须完全确定可复现")

            # 执行完整 pipeline 并重复 apply 10 次验证幂等性
            run = RequirementMiningRun.objects.create(project=self.project, status="pending")
            run = execute_mining_pipeline(self.project, run, use_llm=False)
            self.assertEqual(run.status, "done", run.error)
            self.assertIn("mermaid", run.prd_markdown)
            self.assertIn("erDiagram", run.prd_markdown)
            self.assertIn("产品需求文档（PRD）", run.prd_markdown)
            self.assertIn("分模块功能需求规格", run.prd_markdown)
            self.assertIn("user_profiles", run.prd_markdown)
            # 默认过滤未闭环/待确认项：正文不得出现 /api/unimplemented 或 /api/internal-admin-job 或 待确认问题：
            main_body = run.prd_markdown.split("## 7. 附录")[0]
            self.assertNotIn("待确认问题：", main_body)
            self.assertNotIn("/api/unimplemented", main_body)
            self.assertNotIn("/api/internal-admin-job", main_body)

            res1 = apply_mining_run(run, user=self.user)
            self.assertTrue(res1["ok"])
            first_req_count = Requirement.objects.filter(project=self.project).count()
            first_doc_count = RequirementDocument.objects.filter(project=self.project).count()
            first_clar_count = RequirementClarification.objects.filter(requirement__project=self.project).count()
            first_issue_count = RequirementReviewIssue.objects.filter(requirement__project=self.project).count()
            self.assertGreater(first_req_count, 0)
            self.assertEqual(first_doc_count, 1)

            # 模拟人工编辑第一条需求至 v2，确保后续重跑绝不覆盖人工版本
            edited_req = Requirement.objects.filter(project=self.project).first()
            edited_req.current_version = 2
            edited_req.save(update_fields=["current_version"])
            RequirementVersion.objects.create(
                requirement=edited_req, version_no=2, content="人工精修后的需求正文", acceptance_criteria="人工验收标准", source="edit", created_by=self.user,
            )

            for i in range(10):
                res_n = apply_mining_run(run, user=self.user)
                self.assertTrue(res_n["ok"])
                self.assertEqual(res_n["created_count"], 0, f"第 {i+1} 次重跑不应新建重复需求")
                self.assertEqual(res_n["skipped_manual_count"], 1, "人工编辑版本必须受到保护")

            self.assertEqual(Requirement.objects.filter(project=self.project).count(), first_req_count)
            self.assertEqual(RequirementDocument.objects.filter(project=self.project).count(), first_doc_count)
            self.assertEqual(RequirementClarification.objects.filter(requirement__project=self.project).count(), first_clar_count)
            self.assertEqual(RequirementReviewIssue.objects.filter(requirement__project=self.project).count(), first_issue_count)
            edited_req.refresh_from_db()
            self.assertEqual(edited_req.current_version, 2)

            # 证据查看、复核与漂移检测不误报 runtime_api / legacy_blackbox
            rt_req = Requirement.objects.create(project=self.project, code="REQ-999", title="纯运行时验证", module="测试", current_version=1)
            rt_ver = RequirementVersion.objects.create(requirement=rt_req, version_no=1, content="运行时抓包观察", acceptance_criteria="WHEN 调用 THEN SHALL 返回 200", source="mined")
            RequirementEvidence.objects.create(
                requirement_version=rt_ver, source_type="runtime_api", repo_role="runtime",
                source_ref="runtime:GET /api/live", file_path="runtime:api:GET /api/live", content_hash="abc123",
            )
            RequirementEvidence.objects.create(
                requirement_version=rt_ver, source_type="legacy_blackbox", repo_role="runtime",
                source_ref="blackbox:page:1", file_path="blackbox:page:1", content_hash="def456",
            )
            rev = review_requirement_spec(self.project.id, [rt_req.id])
            self.assertFalse(any(iss["category"] == "no_evidence" for iss in rev["issues"]), rev["issues"])
            drift = detect_requirement_drift(self.project.id, [rt_req.id])
            self.assertEqual(drift["alerts_count"], 0, drift["alerts"])

    def test_apply_syncs_real_codes_and_archives_legacy_preserving_links(self):
        import re
        from apps.testcases.models import TestCase
        from apps.traceability.models import RequirementCaseLink

        # 预置旧需求 REQ-001 ~ REQ-003，并挂接测试用例
        legacy_proj = Project.objects.create(name="旧需求对齐项目", key="LEGACY", owner=self.user)
        legacy_reqs = []
        for idx in range(1, 4):
            r = Requirement.objects.create(project=legacy_proj, code=f"REQ-{idx:03d}", title=f"历史需求 {idx}", module="", status="active")
            RequirementVersion.objects.create(requirement=r, version_no=1, content=f"旧内容 {idx}", source="import")
            legacy_reqs.append(r)
        tc = TestCase.objects.create(project=legacy_proj, code="TC-001", title="旧用例", current_version=1)
        RequirementCaseLink.objects.create(requirement=legacy_reqs[0], requirement_version=1, testcase=tc, testcase_version=1)

        # 构造含 2 条已闭环 + 1 条未闭环(backend_only) 的已完成挖掘任务
        drafts = [
            {
                "origin_key": "mine:ep:1",
                "module": "音频播放与流媒体",
                "title": "统一音频流播放",
                "summary": "流媒体播放",
                "priority": "P0",
                "content": "**用户故事**：听歌。\n\n**交互与处理流程**：\n1. 点击播放。",
                "acceptance_criteria": "- 当用户点击播放时，音频应正常出声。",
                "confidence": "high",
                "cross_status": "verified_fe_be",
                "evidences": [{"source_type": "code_ast", "file_path": "a.js", "line_number": 1, "snippet": "ok"}],
            },
            {
                "origin_key": "mine:ep:2",
                "module": "搜索与热搜",
                "title": "全网在线搜索",
                "summary": "在线搜索",
                "priority": "P1",
                "content": "**用户故事**：搜歌。\n\n**交互与处理流程**：\n1. 输入关键词。",
                "acceptance_criteria": "- 当用户搜索时，系统应返回结果。",
                "confidence": "medium",
                "cross_status": "verified_fe_be",
                "evidences": [{"source_type": "code_ast", "file_path": "b.js", "line_number": 1, "snippet": "ok"}],
            },
            {
                "origin_key": "mine:ep:3",
                "module": "内部运维",
                "title": "未闭环内部任务",
                "summary": "仅后端",
                "priority": "P2",
                "content": "**用户故事**：后台任务。",
                "acceptance_criteria": "- 应当完成任务。",
                "confidence": "low",
                "cross_status": "backend_only",
                "evidences": [{"source_type": "code_ast", "file_path": "c.js", "line_number": 1, "snippet": "ok"}],
            },
        ]
        raw_prd = "\n".join([
            "# 测试 · 产品需求文档（PRD）",
            "",
            "## 1. 文档信息与产品概览",
            "",
            "| 项目 | 内容 |",
            "|---|---|",
            "| 业务模块 / 正式需求数 | 3 个业务模块 / 3 条正式功能需求 |",
            "",
            "## 4. 分模块功能需求规格",
            "",
            "### 4.1 音频播放与流媒体",
            "| REQ-001 | 统一音频流播放 | P0 | 流媒体播放 |",
            "#### REQ-001 统一音频流播放",
            "旧正文 1",
            "",
            "### 4.2 搜索与热搜",
            "| REQ-002 | 全网在线搜索 | P1 | 在线搜索 |",
            "#### REQ-002 全网在线搜索",
            "旧正文 2",
            "",
            "### 4.3 内部运维",
            "| REQ-003 | 未闭环内部任务 | P2 | 仅后端 |",
            "#### REQ-003 未闭环内部任务",
            "旧正文 3",
            "",
            "## 7. 附录：技术追溯索引",
            "| REQ-001 | 音频播放与流媒体 | 统一音频流播放 | 前后端已闭环 | `a.js` |",
            "| REQ-002 | 搜索与热搜 | 全网在线搜索 | 前后端已闭环 | `b.js` |",
            "| REQ-003 | 内部运维 | 未闭环内部任务 | 单端可见 | `c.js` |",
        ])
        run = RequirementMiningRun.objects.create(
            project=legacy_proj, status="done", draft_requirements=drafts, prd_markdown=raw_prd,
        )

        rejected = apply_mining_run(run, user=self.user, only_confirmed=True, archive_previous=True)
        self.assertFalse(rejected["ok"])
        self.assertEqual(legacy_proj.requirements.count(), 3)
        res = apply_mining_run(run, user=self.user, only_confirmed=True)
        self.assertTrue(res["ok"])
        self.assertEqual(res["created_count"], 2)
        self.assertEqual(res["archived_count"], 0)
        self.assertEqual(legacy_proj.requirements.filter(status="active").count(), 5)
        self.client.force_login(self.user)
        for old in legacy_reqs:
            response = self.client.post(f"/api/requirements/{old.id}/archive", {
                "version": 1, "confirmed": True, "code": old.code, "evidence": "review-"+old.code,
                "reason": "逐条复核通过"}, content_type="application/json")
            self.assertEqual(response.status_code, 200)
        self.assertEqual(Requirement.objects.filter(project=legacy_proj, status="archived").count(), 3)
        # 历史用例关联必须 100% 保留
        self.assertEqual(RequirementCaseLink.objects.filter(testcase=tc, requirement=legacy_reqs[0]).count(), 1)

        # 启用需求与 PRD 标题编号 1:1 完全一致，无撞号、无未闭环项残留
        active_reqs = list(Requirement.objects.filter(project=legacy_proj, status="active").order_by("code"))
        self.assertEqual([r.code for r in active_reqs], ["REQ-004", "REQ-005"])
        run.refresh_from_db()
        doc = run.prd_document
        self.assertIsNotNone(doc)
        prd_headings = re.findall(r"^####\s+(REQ-\d+)\s+(.+)$", doc.content, flags=re.M)
        self.assertEqual(prd_headings, [(r.code, r.title) for r in active_reqs])
        self.assertNotIn("未闭环内部任务", doc.content)
        self.assertNotIn("内部运维", doc.content)
        self.assertIn("REQ-004", doc.content)
        self.assertIn("REQ-005", doc.content)
        self.assertEqual(doc.content.count("| 同步状态 |"), 1)

        # 二次幂等重跑不得产生重复同步行或改动 PRD
        first_content = doc.content
        res2 = apply_mining_run(run, user=self.user, only_confirmed=True)
        self.assertTrue(res2["ok"])
        self.assertEqual(res2["created_count"], 0)
        self.assertEqual(res2["archived_count"], 0)
        doc.refresh_from_db()
        self.assertEqual(doc.content, first_content)
        self.assertEqual(doc.content.count("| 同步状态 |"), 1)

