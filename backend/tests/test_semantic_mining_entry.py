"""Offline entry-point and authorization tests, not evidence of live model quality."""
import tempfile
from pathlib import Path
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase

from apps.projects.models import Project, ProjectMember
from apps.requirements_mgmt.mining_service import execute_mining_pipeline
from apps.requirements_mgmt.models import ProjectCodeSource, RequirementMiningRun


class SemanticMiningEntryTests(TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / "main.py").write_text(
            '@app.get("/api/stock")\ndef view():\n    return {"count": 1}\n',
            encoding="utf-8",
        )
        (self.root / 'index.html').write_text('<h1>Inventory</h1><script>fetch("/api/stock")</script>')
        self.owner = get_user_model().objects.create(username="owner-semantic")
        self.project = Project.objects.create(name="isolated", key="SEM", owner=self.owner)
        ProjectCodeSource.objects.create(project=self.project, role="fullstack",
            name="source", source_type="local", local_path=str(self.root))
        self.client.force_login(self.owner)
        self.start_url = f"/api/projects/{self.project.pk}/requirements/mine"

    def test_new_flag_requires_explicit_boolean_and_project_permission(self):
        with patch("threading.Thread.start"):
            for invalid in ("true", 1, None, []):
                self.assertEqual(self.client.post(self.start_url,
                    {"use_semantic_llm": invalid}, content_type="application/json").status_code, 400)
            self.assertFalse(RequirementMiningRun.objects.exists())
            for body, expected in (({}, False), ({"use_llm": True}, False),
                                  ({"use_semantic_llm": True}, True)):
                response = self.client.post(self.start_url, body, content_type="application/json")
                self.assertEqual(response.status_code, 201, response.content)
                row = RequirementMiningRun.objects.get(pk=response.json()["id"])
                self.assertIs(row.options["use_semantic_llm"], expected)
            viewer = get_user_model().objects.create(username="readonly")
            ProjectMember.objects.create(user=viewer, project=self.project, role="viewer")
            self.client.force_login(viewer)
            self.assertEqual(self.client.post(self.start_url, {"use_semantic_llm": True},
                content_type="application/json").status_code, 403)

    def test_rule_and_old_question_mode_never_start_semantic_transfer(self):
        with patch("apps.requirements_mgmt.semantic_discovery.generate_semantic_candidates") as generate, \
             patch("apps.requirements_mgmt.model_suggestions.suggest_next", return_value={"accepted": 0}):
            for old_opt in (False, True):
                run = execute_mining_pipeline(self.project, RequirementMiningRun.objects.create(project=self.project),
                    use_llm=old_opt, include_unconfirmed=True)
                self.assertEqual(run.status, "done", run.error)
                self.assertNotIn("semantic_discovery", run.stats)
            generate.assert_not_called()
            self.assertFalse(self.project.requirements.exists())

    def test_explicit_model_mode_invokes_and_keeps_review_only(self):
        def simulate(drafts, index, **options):
            self.assertIs(options["enabled"], True)
            self.assertIs(options["allow_fact_transfer"], True)
            self.assertTrue(index["facts"])
            base = drafts[0]
            drafts.append({**base, "origin_key": "model-test", "title": "待核实模型假设",
                           "candidate_origin": "model_hypothesis",
                           "semantic_kind": "behavior_candidate", "confidence": "high"})
            return {"message": "offline transport fixture"}
        with patch("apps.requirements_mgmt.semantic_discovery.generate_semantic_candidates", side_effect=simulate):
            run = execute_mining_pipeline(self.project, RequirementMiningRun.objects.create(project=self.project),
                use_semantic_llm=True, include_unconfirmed=True)
        self.assertEqual(run.status, "done", run.error)
        self.assertEqual(run.stats["semantic_discovery"]["message"], "offline transport fixture")
        hypothesis = next(d for d in run.draft_requirements if d["origin_key"] == "model-test")
        self.assertEqual(hypothesis["semantic_kind"], "technical_lead")
        self.assertEqual(hypothesis["confidence"], "low")
        self.assertIn(hypothesis["review_state"], ("unknown", "conflict"))
        self.assertFalse(self.project.requirements.exists())
        response = self.client.post(f"/api/requirements/mining-runs/{run.pk}/apply",
            {"selected_origin_keys": ["model-test"]}, content_type="application/json")
        self.assertEqual(response.status_code, 409, response.content)
        self.assertFalse(self.project.requirements.exists())

    def test_old_bulk_api_cannot_promote_model_hypotheses(self):
        row = dict(module="inventory", origin_key="model", title="candidate",
                   cross_status="verified_fe_be", review_state="inference",
                   semantic_kind="behavior_candidate", candidate_origin="model_hypothesis")
        run = RequirementMiningRun.objects.create(project=self.project, status="done", draft_requirements=[row])
        for body in ({}, {"only_confirmed": True}, {"selected_origin_keys": ["model"]}):
            response = self.client.post(f"/api/requirements/mining-runs/{run.id}/apply",
                body, content_type="application/json")
            self.assertEqual(response.status_code, 409)
        self.assertFalse(self.project.requirements.exists())
