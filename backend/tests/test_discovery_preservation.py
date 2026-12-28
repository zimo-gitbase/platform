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

    def test_two_batches_share_a_document_without_losing_the_source_preview(self):
        self.run.prd_markdown = "| 业务模块 / 候选需求数 | 20 |\n### 4.1 current\n" + "".join(
            f"#### REQ-{i+1:03d} candidate-{i}\ntext-{i}\n" for i in range(20))
        self.run.save()
        for n, i in enumerate([12,1,12]):
            summary = self.post(self.url, {"selected_origin_keys":[f"origin-{i}"]},201)
            self.assertEqual(summary["synced_req_count"],min(n+1,2))
        self.run.refresh_from_db()
        self.assertEqual(self.run.prd_markdown.count("#### REQ-"),20)
        md = self.run.prd_document.content
        self.assertIn("#### REQ-002 candidate-12\n",md)
        self.assertIn("#### REQ-003 candidate-1\n",md)
        self.assertEqual(md.count("#### REQ-"),2)

    def test_add_evidence_without_rewriting_identical_version_or_same_title(self):
        data = {"selected_origin_keys":["origin-0"]}
        self.post(self.url,data,201)
        first = self.project.requirements.get(origin_key="origin-0")
        self.run.draft_requirements[0]["evidences"] = [{"source_type":"runtime_api","source_ref":"GET /a"}]*2
        self.run.save()
        self.assertEqual(self.post(self.url,data,201)["evidence_added"],1)
        self.assertEqual(self.post(self.url,data,201)["evidence_added"],0)
        self.assertEqual(first.versions.get().evidences.count(),1)
        self.run.draft_requirements[1].update(title=first.title,content="other")
        self.run.save()
        self.assertEqual(self.post(self.url,{"selected_origin_keys":["origin-1"]},201)["created_count"],1)
        self.assertEqual(first.versions.get().content,"v1")

    def test_replaying_an_older_snapshot_does_not_revert_a_newer_version(self):
        data = {"selected_origin_keys":["origin-0"]}
        self.post(self.url,data,201)
        newer = RequirementMiningRun.objects.create(project=self.project,status="done",draft_requirements=[
            {**self.run.draft_requirements[0],"content":"v2"}])
        self.assertEqual(self.post(f"/api/requirements/mining-runs/{newer.id}/apply",data,201)["updated_count"],1)
        self.assertEqual(self.post(self.url,data,201)["updated_count"],0)
        req = self.project.requirements.get(origin_key="origin-0")
        self.assertEqual(req.current_version,2)
        self.assertEqual(req.versions.get(version_no=2).content,"v2")

    def test_human_review_cannot_overwrite_stale_versions_or_copy_suggestions(self):
        self.run.draft_requirements[0].update(acceptance_criteria="待核对",evidences=[{"file_path":"a.py"}])
        self.run.save()
        self.post(self.url,{"selected_origin_keys":["origin-0"]},201)
        req = self.project.requirements.get(origin_key="origin-0")
        path = f"/api/requirements/{req.pk}"
        decision = dict(content="v2",base_version=1,acceptance_criteria="独立验收")
        self.post(path+"/upgrade",{**decision,"acceptance_criteria":" "},400)
        self.post(path+"/upgrade",{**decision,"base_version":True},409)
        self.assertNotIn("regen",self.post(path+"/upgrade",decision,200))
        self.post(path+"/upgrade",decision,409)
        current,previous = self.client.get(path+"/").json()["versions"]
        self.assertEqual((current["acceptance_criteria"],current["evidence_refs"]),("独立验收",[]))
        self.assertEqual((previous["acceptance_criteria"],previous["evidence_refs"]),("待核对",["a.py"]))
        viewer = get_user_model().objects.create(username="readonly")
        ProjectMember.objects.create(project=self.project,user=viewer,role="viewer")
        self.client.force_login(viewer)
        self.post(path+"/upgrade",{**decision,"base_version":2},403)

    def test_reapply_does_not_reopen_resolved_review_issues(self):
        item = dict(origin_key="origin-0",category="scenario_gap",description="待复核",fact_ids=["one","two"])
        self.run.review_summary = {"issues":[item,item]}
        self.run.save()
        data = {"selected_origin_keys":["origin-0"]}
        self.assertEqual(self.post(self.url,data,201)["review_issues_created"],1)
        req = self.project.requirements.get(origin_key="origin-0")
        issue = req.review_issues.get()
        self.assertEqual(issue.code_location, "one、two")
        issue.status = "resolved"
        issue.save()
        self.assertEqual(self.post(self.url,data,201)["review_issues_created"],0)
        self.assertEqual(req.review_issues.get().status,"resolved")
        other = RequirementMiningRun.objects.create(project=self.project,status="done",
            draft_requirements=[{**self.run.draft_requirements[0],"content":"revised"}],
            review_summary=self.run.review_summary)
        self.assertEqual(self.post(f"/api/requirements/mining-runs/{other.id}/apply",data,201)["review_issues_created"],1)
        self.assertEqual(req.review_issues.filter(status="open").count(),1)
