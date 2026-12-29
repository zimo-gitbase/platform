import json
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.db.models.deletion import RestrictedError

from apps.core.models import AuditLog
from apps.projects.models import Project, ProjectMember, ProductModule
from apps.requirements_mgmt.models import Requirement, RequirementVersion, RequirementReverseJob
from apps.testcases.models import TestCase as Case
from apps.defects.models import Defect
from apps.traceability.models import RequirementCaseLink
from apps.executions.models import TestPlan, ExecutionRun, ExecutionResult


@override_settings(PLATFORM_AUTH_REQUIRED=False)
class ProjectDeletionTests(TestCase):
    def setUp(self):
        user = get_user_model()
        self.owner = user.objects.create_user(username="delete-owner")
        self.member = user.objects.create_user(username="delete-member", is_staff=True)
        self.p = Project.objects.create(name="Disposable", key="DELETEQA", owner=self.owner)
        self.other = Project.objects.create(name="Separate", key="KEEPQA", owner=self.owner)
        ProjectMember.objects.create(project=self.p, user=self.member, role="admin")
        self.client.force_login(self.owner)
        self.preview = f"/api/projects/{self.p.pk}/delete-preview"
        self.delete = f"/api/projects/{self.p.pk}/delete"
        patcher=patch("apps.projects.project_deletion._runtime_status", return_value=("checked",[]))
        patcher.start()
        self.addCleanup(patcher.stop)

    def proof(self):
        r=self.client.get(self.preview)
        self.assertEqual(r.status_code,200,r.content)
        return r.json()

    def delete_with(self, confirmation, **kw):
        payload={"confirmation":confirmation,"confirm":True,"confirm_key":self.p.key,"runtime_stopped":True,**kw}
        return self.client.post(self.delete, json.dumps(payload), content_type="application/json")

    def test_owner_preview_and_delete_entire_nested_project_only(self):
        module=ProductModule.objects.create(project=self.p,name="Top",path="Top",stable_key="top")
        child=ProductModule.objects.create(project=self.p,parent=module,name="Child",path="Top/Child",stable_key="child")
        with self.assertRaises(RestrictedError):
            module.delete()
        req=Requirement.objects.create(project=self.p,code="REQ-1",title="QA",module_node=child)
        RequirementVersion.objects.create(requirement=req,version_no=1,content="fixture")
        case=Case.objects.create(project=self.p,code="TC-1",title="QA",kind="ui",module_node=child)
        bug=Defect.objects.create(project=self.p,code="BUG-1",title="QA",module_node=child)
        plan=TestPlan.objects.create(project=self.p,name="Completed")
        run=ExecutionRun.objects.create(plan=plan,status="finished")
        ExecutionResult.objects.create(run=run,testcase=case,testcase_version=1,status="passed")
        RequirementCaseLink.objects.create(requirement=req,requirement_version=1,testcase=case,testcase_version=1)
        keep=Requirement.objects.create(project=self.other,code="REQ-1",title="Separate")
        proof=self.proof()
        impact={row["label"]:row["count"] for row in proof["impact"]}
        self.assertEqual(impact["功能模块"],2)
        self.assertEqual(impact["需求"],1)
        self.assertEqual(impact["执行结果"],1)
        self.assertTrue(Project.objects.filter(pk=self.p.pk).exists())
        self.assertEqual(self.delete_with(proof["confirmation"],confirm_key="wrong").status_code,400)
        self.assertEqual(self.delete_with(proof["confirmation"],runtime_stopped=False).status_code,400)
        self.assertEqual(self.client.get(self.delete).status_code,405)
        response=self.delete_with(proof["confirmation"])
        self.assertEqual(response.status_code,200,response.content)
        self.assertEqual(response.json()["deleted_records"],proof["total_records"])
        self.assertFalse(Project.objects.filter(pk=self.p.pk).exists())
        for model in (Requirement,Case,Defect,ProductModule,TestPlan):
            self.assertFalse(model.objects.filter(project_id=self.p.pk).exists())
        self.assertTrue(Requirement.objects.filter(pk=keep.pk,project=self.other).exists())
        self.assertTrue(AuditLog.objects.filter(action="project_deleted",object_id=str(self.p.pk),actor=self.owner).exists())
        replayed=self.delete_with(proof["confirmation"])
        self.assertIn(replayed.status_code,(403,404),replayed.content)

    def test_member_cannot_preview_or_reuse_owner_token(self):
        proof=self.proof()
        self.client.force_login(self.member)
        listed=self.client.get("/api/projects/").json()["projects"]
        self.assertFalse(next(p for p in listed if p["id"]==self.p.pk)["can_delete"])
        self.assertEqual(self.client.get(self.preview).status_code,404)
        self.assertEqual(self.delete_with(proof["confirmation"]).status_code,403)
        self.assertTrue(Project.objects.filter(pk=self.p.pk).exists())

    def test_existing_superuser_can_manage_legacy_project_and_token_binds_actor(self):
        admin=get_user_model().objects.create_superuser(username="system-admin",password="test-password")
        second=get_user_model().objects.create_superuser(username="system-admin-two",password="test-password")
        self.client.force_login(admin)
        row=next(p for p in self.client.get("/api/projects/").json()["projects"] if p["id"]==self.p.pk)
        self.assertTrue(row["can_delete"])
        proof=self.proof()
        self.client.force_login(second)
        self.assertEqual(self.delete_with(proof["confirmation"]).status_code,403)
        self.client.force_login(admin)
        ok=self.delete_with(proof["confirmation"])
        self.assertEqual(ok.status_code,200,ok.content)
        self.assertTrue(Project.objects.filter(pk=self.other.pk).exists())
        self.assertTrue(AuditLog.objects.filter(action="project_deleted",actor=admin,object_id=str(self.p.pk)).exists())

    def test_stale_confirmation_and_running_job_do_not_delete(self):
        proof=self.proof()
        Requirement.objects.create(project=self.p,code="REQ-1",title="New since preview")
        self.assertEqual(self.delete_with(proof["confirmation"]).status_code,409)
        job=RequirementReverseJob.objects.create(project=self.p,status="running")
        blocked=self.proof()
        self.assertTrue(blocked["blockers"])
        self.assertIsNone(blocked["confirmation"])
        job.status="done";job.save(update_fields=["status"])
        proof=self.proof()
        # Same record count, but a live runtime changes after preview.
        with patch("apps.projects.project_deletion._runtime_status",return_value=("active",["预览会话仍在运行"])):
            self.assertEqual(self.delete_with(proof["confirmation"]).status_code,409)
        self.assertTrue(Project.objects.filter(pk=self.p.pk).exists())

    def test_cross_project_relationship_is_refused_without_partial_delete(self):
        req=Requirement.objects.create(project=self.p,code="REQ-1",title="QA")
        case=Case.objects.create(project=self.other,code="TC-1",title="Other",kind="api")
        cross=RequirementCaseLink.objects.create(requirement=req,requirement_version=1,testcase=case,testcase_version=1)
        r=self.client.get(self.preview)
        self.assertEqual(r.status_code,409,r.content)
        self.assertTrue(RequirementCaseLink.objects.filter(pk=cross.pk).exists())
        self.assertTrue(Project.objects.filter(pk=self.p.pk).exists())
        self.assertTrue(Case.objects.filter(pk=case.pk).exists())

    def test_cross_project_set_null_is_refused(self):
        module=ProductModule.objects.create(project=self.p,name="Local",path="Local",stable_key="local")
        foreign=Requirement.objects.create(project=self.other,code="REQ-1",title="Other",module_node=module)
        r=self.client.get(self.preview)
        self.assertEqual(r.status_code,409,r.content)
        foreign.refresh_from_db()
        self.assertEqual(foreign.module_node_id,module.pk)
        self.assertTrue(Project.objects.filter(pk=self.p.pk).exists())
