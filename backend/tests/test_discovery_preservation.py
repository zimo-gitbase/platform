"""Transactional checks against synthetic records generated in Django's temporary database."""
from django.contrib.auth import get_user_model
from django.test import TestCase

from apps.core.models import AuditLog
from apps.projects.models import Project, ProjectMember
from apps.requirements_mgmt.models import Requirement, RequirementMiningRun, RequirementVersion
from apps.requirements_mgmt.services import create_requirement


class PreservationTests(TestCase):
    def setUp(self):
        self.owner = get_user_model().objects.create(username="steven")
        self.project = Project.objects.create(name="isolated", key="P", owner=self.owner)
        self.old = create_requirement(self.project, "未入选", "独立输入")
        self.run = RequirementMiningRun.objects.create(
            project=self.project, status="done", draft_requirements=[
                {"origin_key":f"origin-{i}", "module":"current", "title":f"candidate-{i}",
                 "content":"v1","cross_status":"verified_fe_be"} for i in range(20)])
        self.url = f"/api/requirements/mining-runs/{self.run.id}/apply"
        self.archive = f"/api/requirements/{self.old.pk}/archive"
        self.decision = dict(code=self.old.code, version=1, reason="人工复核", evidence="review-1", confirmed=True)

    def post(self, path, data, status):
        r = self.client.post(path, data, content_type="application/json")
        self.assertEqual(r.status_code, status, r.content[:250])
        return r.json()

    def test_partial_discovery_does_not_replace_existing_requirements(self):
        rows = [Requirement(project=self.project, code=f"REQ-{i:03d}", title=f"保留 {i}") for i in range(2,273)]
        Requirement.objects.bulk_create(rows)
        RequirementVersion.objects.bulk_create([
            RequirementVersion(requirement=r, version_no=1, source="manual", content=r.title) for r in rows])
        ids = list(self.project.requirements.values_list("pk",flat=True))
        self.assertEqual(len(ids), 272)
        for data in ({"archive_previous":True},{"selected_origin_keys":[]},
                     {"selected_origin_keys":["unknown"]},{"selected_origin_keys":[{}]}):
            self.post(self.url, data, 409)
        self.assertEqual(self.project.requirements.count(),272)
        self.assertEqual(self.post(self.url,{},201)["created_count"],20)
        self.assertEqual(self.post(self.url,{},201)["created_count"],0)
        self.assertEqual(self.project.requirements.filter(pk__in=ids,status="active",current_version=1).count(),272)
        self.assertEqual(self.project.requirements.filter(status="active").count(),292)
        self.assertFalse(AuditLog.objects.filter(action="requirement.archive").exists())

    def test_archive_requires_evidence_explicit_confirmation_and_current_version(self):
        for override,code in [({"version":True},409),({"version":2},409),({"confirmed":1},400),
                              ({"code":"wrong"},400),({"reason":""},400),({"evidence":" "},400)]:
            self.post(self.archive,{**self.decision,**override},code)
        self.old.refresh_from_db()
        self.assertEqual(self.old.status,"active")
        self.post(self.archive,self.decision,200)
        self.post(self.archive,self.decision,409)
        audit = AuditLog.objects.get(action="requirement.archive")
        self.assertEqual(audit.detail["evidence"],"review-1")
        self.assertEqual(audit.actor_id,self.owner.id)
        self.assertEqual(self.old.versions.get().content, "独立输入")

    def test_archive_does_not_authorize_a_later_reactivation(self):
        self.post(self.url,{},201)
        row = self.project.requirements.get(origin_key="origin-2")
        self.post(f"/api/requirements/{row.pk}/archive",{**self.decision,"code":row.code},200)
        self.run.draft_requirements[2]["content"]="unapproved change"
        self.run.save()
        self.assertEqual(self.post(self.url,{},201)["skipped_archived_count"],1)
        row.refresh_from_db()
        self.assertEqual((row.status,row.current_version),("archived",1))

    def test_viewer_cannot_archive(self):
        user = get_user_model().objects.create(username="viewer")
        ProjectMember.objects.create(project=self.project,user=user,role="viewer")
        self.client.force_login(user)
        self.post(self.archive,self.decision,403)
