"""Offline protocol fixtures, not a model quality evaluation."""
import json
import os
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase

from apps.projects.models import Project, ProjectMember
from apps.requirements_mgmt.model_suggestions import progress, suggest_next
from apps.requirements_mgmt.models import RequirementMiningRun


class SuggestionTests(TestCase):
    def setUp(self):
        user = get_user_model().objects.create(username="reviewer")
        self.client.force_login(user)
        self.project = Project.objects.create(owner=user, key="S", name="isolated")
        self.rows = [dict(origin_key=f"k{i}",title=f"candidate{i}",content="same",acceptance_criteria="independent",
                          fact_ids=[f"f{i}"] if i < 17 else []) for i in range(18)]
        self.run = RequirementMiningRun.objects.create(
            status="done",project=self.project,options={"use_llm":True},draft_requirements=self.rows,
            stats={"suggestions":progress(self.rows)})
        self.url = f"/api/requirements/mining-runs/{self.run.id}/suggestions"

    def test_no_configuration_skips_network_and_preserves_drafts(self):
        with patch("apps.core.llm_config.get_global_llm_config",return_value={}), \
                patch.dict(os.environ,{},clear=True), patch("requests.post") as send:
            info = suggest_next(self.rows)
            send.assert_not_called()
        self.assertEqual([info[k] for k in ("pending","rejected","unsupported")],[9,8,1])
        self.assertTrue(all(r["acceptance_criteria"] == "independent" for r in self.rows))

    def test_resume_retries_after_untouched_candidates_and_never_rewrites(self):
        batches = []
        def fixture(system, payload, **options):
            rows = json.loads(payload)
            batches.append([row["origin_key"] for row in rows])
            answer = [dict(origin_key=r["origin_key"],fact_id=r["fact_id"],question="有无独立反例？") for r in rows]
            if len(batches) == 1:
                answer[0]["fact_id"] = "another"
                answer[1]["question"] = "是否存在 /api/fiction ？"
                answer[2]["acceptance_criteria"] = "invented"
                answer[3]["question"] = "是否达到 993 项？"
            return answer
        with patch("apps.requirements_mgmt.prd_engine._llm_chat_json",side_effect=fixture):
            for expected in (4,12,17):
                response = self.client.post(self.url)
                self.assertEqual(response.status_code,200)
                self.assertEqual(response.json()["accepted"],expected)
            self.assertEqual(self.client.post(self.url).status_code,409)
        self.assertEqual(batches[1][0],"k8")
        self.assertEqual(batches[2],["k16","k0","k1","k2","k3"])
        self.run.refresh_from_db()
        for row in self.run.draft_requirements:
            self.assertEqual(row["acceptance_criteria"],"independent")
            self.assertEqual(row["content"],"same")
            self.assertEqual("model_note" in row, bool(row["fact_ids"]))

    def test_disabled_busy_and_read_only_do_not_start_calls(self):
        self.run.options = {"use_llm":False}
        self.run.save()
        with patch("apps.requirements_mgmt.prd_engine._llm_chat_json") as call:
            self.assertEqual(self.client.post(self.url).status_code,409)
            self.run.options["use_llm"] = True
            self.run.stats["suggestions"]["lease_until"] = 9999999999
            self.run.save()
            self.assertEqual(self.client.post(self.url).status_code,409)
            viewer = get_user_model().objects.create(username="observer")
            ProjectMember.objects.create(user=viewer,project=self.project,role="viewer")
            self.client.force_login(viewer)
            self.assertEqual(self.client.post(self.url).status_code,403)
            call.assert_not_called()
