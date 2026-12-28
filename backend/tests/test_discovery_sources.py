"""Use isolated projects. Never compare discovery with the user's requirement history."""
import tempfile
from pathlib import Path

from django.contrib.auth import get_user_model
from django.test import TestCase

from apps.projects.models import DiscoveredApi, Project
from apps.requirements_mgmt.cross_verify import build_cross_verification, cluster_modules
from apps.requirements_mgmt.mining_service import execute_mining_pipeline
from apps.requirements_mgmt.models import ProjectCodeSource, RequirementMiningRun
from apps.requirements_mgmt.prd_engine import synthesize_requirements


class DiscoverySources(TestCase):
    def setUp(self):
        owner = get_user_model().objects.create(username="reviewer")
        self.project = Project.objects.create(name="独立项目", key="DS", owner=owner)
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        ProjectCodeSource.objects.create(project=self.project, name="local", role="fullstack",
                                         source_type="local", local_path=str(self.root))

    def mine(self, **opts):
        run = RequirementMiningRun.objects.create(project=self.project)
        run = execute_mining_pipeline(self.project, run, use_llm=False, **opts)
        self.assertEqual(run.status, "done", run.error)
        return run

    def test_generic_words_do_not_select_a_product(self):
        slugs = ("search", "query", "import", "cache", "ai/assistant")
        (self.root / "index.html").write_text(
            '<h1>病历检索</h1><button>AI assistant</button><script>\n'
            + ''.join(f'fetch("/api/{s}");\n' for s in slugs) + '</script>')
        (self.root / "main.py").write_text(''.join(
            f'@app.get("/api/{s}")\ndef api_{i}():\n    return {{}}\n' for i,s in enumerate(slugs)))
        DiscoveredApi.objects.create(project=self.project, source="runtime", method="GET",
                                     path="/api/search", fingerprint="previous-session")
        run = self.mine(include_unconfirmed=True)
        self.assertEqual(run.stats["runtime_network"], 0)
        self.assertEqual(run.cross_verify_report["summary"]["verified_fe_be"], len(slugs))
        self.assertEqual(run.cross_verify_report["summary"]["verified_triple"], 0)
        self.assertIn("病历检索", run.prd_markdown)
        for text in ("歌单", "选歌", "音频", "切歌", "播放", "热搜", "已运行验证", "正式功能需求", "跨端协同"):
            self.assertNotIn(text, run.prd_markdown)
        self.assertIn("流程顺序待确认", run.prd_markdown)
        self.assertTrue(all(d["open_questions"] for d in run.draft_requirements))

    def test_single_ui_evidence_not_a_verified_feature(self):
        (self.root / "assistant.html").write_text('<h1>AI 助手</h1><button>校对文稿</button>')
        self.assertEqual(self.mine().draft_requirements, [])
        draft, = self.mine(include_unconfirmed=True).draft_requirements
        self.assertEqual(draft["cross_status"], "frontend_only")
        self.assertIn("校对文稿", draft["content"])
        self.assertNotIn("选歌", draft["content"])

    def test_legitimate_product_labels_survive(self):
        (self.root / "index.html").write_text('<h1>歌单管理</h1><button>播放歌曲</button>')
        prd = self.mine(include_unconfirmed=True).prd_markdown
        self.assertIn("歌单管理", prd)
        self.assertIn("播放歌曲", prd)
        self.assertNotIn("续播", prd)

    def test_native_command_and_schema_not_imagined(self):
        graph = {"frontend_calls":[{"path":"tauri://load_report", "method":"IPC"}],
                 "db_models":[{"name":"play_history", "file_path":"schema.sql", "line_number":1}]}
        report = build_cross_verification([graph])
        modules = cluster_modules([graph], report)
        items, _ = synthesize_requirements(modules, [graph], {}, include_unconfirmed=True)
        self.assertEqual({d["cross_status"] for d in items}, {"frontend_only","schema_only"})
        self.assertNotIn("音频", str(items))
        self.assertNotIn("播放", str(items))

    def test_inconsistent_sources_never_count_as_matched(self):
        for method, code, category in [("PUT",200,"conflict"), ("GET",None,"incomplete"), ("GET",500,"conflict")]:
            row = {"path":"/api/query", "method":"GET"}
            report = build_cross_verification([{"backend_routes":[row],"frontend_calls":[row]}],
                                               {"network":[{**row,"status":code,"method":method}]})
            self.assertEqual(report["endpoints"][0]["status"],category)
            self.assertEqual(report["summary"]["verified_total"],0)
