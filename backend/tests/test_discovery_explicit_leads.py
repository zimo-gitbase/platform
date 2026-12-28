"""Verify the real HTTP apply entry; fresh projects with no requirement history."""
from django.contrib.auth import get_user_model
from django.test import TestCase

from apps.projects.models import Project
from apps.requirements_mgmt.models import RequirementMiningRun


class ExplicitTechnicalLeadsTests(TestCase):
    def setUp(self):
        self.owner = get_user_model().objects.create(username="owner")
        self.project = Project.objects.create(name="empty",key="EMPTY",owner=self.owner)
        self.client.force_login(self.owner)

    def run_for(self, *kinds):
        rows = []
        for index, kind in enumerate(kinds):
            row = dict(module="inventory",origin_key=f"key-{index}",title=f"source-{index}",
                       cross_status="verified_fe_be",review_state="inference")
            if kind is not None:
                row["semantic_kind"] = kind
            rows.append(row)
        run = RequirementMiningRun.objects.create(project=self.project,status="done",draft_requirements=rows)
        return f"/api/requirements/mining-runs/{run.pk}/apply"

    def apply(self, path, body):
        return self.client.post(path, body, content_type="application/json")

    def test_default_batch_skips_technical_until_explicit_then_remains_idempotent(self):
        path = self.run_for("technical_lead","behavior_candidate","technical_lead")
        implicit = self.apply(path, {"only_confirmed":True})
        self.assertEqual(implicit.status_code,201)
        self.assertEqual(implicit.json()["deferred_technical_count"],2)
        self.assertEqual(set(self.project.requirements.values_list("origin_key",flat=True)),{"key-1"})
        reply = self.apply(path, {"selected_origin_keys":["key-2"]})
        self.assertEqual(reply.status_code,201)
        self.assertEqual(reply.json()["deferred_technical_count"],0)
        self.assertEqual(set(self.project.requirements.values_list("origin_key",flat=True)),{"key-1","key-2"})
        self.assertEqual(self.apply(path,{}).json()["created_count"],0)
        self.assertEqual(self.apply(path,{"selected_origin_keys":["key-2"]}).json()["created_count"],0)

    def test_only_leads_or_bad_selection_make_no_writes(self):
        path = self.run_for("technical_lead")
        for payload in ({}, {"only_confirmed":True}, {"selected_origin_keys":[]}, {"selected_origin_keys":["bogus"]}):
            reply = self.apply(path,payload)
            self.assertEqual(reply.status_code,409)
            self.assertFalse(self.project.requirements.exists())
        self.assertIn("技术线索",self.apply(path,{}).json()["error"])

    def test_old_run_without_kind_retains_api_behavior(self):
        path = self.run_for(None,None)
        result = self.apply(path,{})
        self.assertEqual(result.status_code,201)
        self.assertEqual(result.json()["deferred_technical_count"],0)
        self.assertEqual(self.project.requirements.count(),2)
