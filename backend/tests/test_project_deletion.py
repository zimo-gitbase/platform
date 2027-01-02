import json
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.utils import timezone

from apps.core.models import AuditLog
from apps.projects.models import Project, ProjectMember, ProductModule, ApiFuzzRun
from apps.requirements_mgmt.models import Requirement, RequirementVersion, RequirementReverseJob
from apps.testcases.models import TestCase as Case
from apps.defects.models import Defect
from apps.traceability.models import RequirementCaseLink
from apps.executions.models import TestPlan, ExecutionRun, ExecutionResult


@override_settings(PLATFORM_AUTH_REQUIRED=False)
class ProjectDeletionTests(TestCase):
    def setUp(self):
        user=get_user_model()
        self.owner=user.objects.create_user(username="delete-owner")
        self.member=user.objects.create_user(username="delete-member",is_staff=True)
        self.p=Project.objects.create(name="Disposable",key="DELETEQA",owner=self.owner)
        self.other=Project.objects.create(name="Separate",key="KEEPQA",owner=self.owner)
        ProjectMember.objects.create(project=self.p,user=self.member,role="admin")
        self.client.force_login(self.owner)
        base=f"/api/projects/{self.p.pk}"
        self.preview=base+"/delete-preview";self.delete=base+"/delete";self.stop=base+"/delete-stop-tasks"
        patcher=patch("apps.projects.project_deletion._runtime_status",return_value=("checked",[]))
        patcher.start();self.addCleanup(patcher.stop)

    def proof(self):
        r=self.client.get(self.preview)
        self.assertEqual(r.status_code,200,r.content)
        return r.json()

    def delete_with(self,confirmation,**kw):
        return self.client.post(self.delete,json.dumps({"confirmation":confirmation,"confirm":True,
            "confirm_key":self.p.key,"runtime_stopped":True,**kw}),content_type="application/json")

    def stop_with(self,proof,confirm=True):
        return self.client.post(self.stop,json.dumps({"confirmation":proof["stop_confirmation"],"confirm_stop":confirm}),
                                content_type="application/json")

    def test_soft_delete_retains_every_asset_hides_normal_access_and_reuses_key(self):
        module=ProductModule.objects.create(project=self.p,name="Top",path="Top",stable_key="top")
        child=ProductModule.objects.create(project=self.p,parent=module,name="Child",path="Top/Child",stable_key="child")
        req=Requirement.objects.create(project=self.p,code="REQ-1",title="QA",module_node=child)
        version=RequirementVersion.objects.create(requirement=req,version_no=1,content="retained")
        case=Case.objects.create(project=self.p,code="TC-1",title="QA",kind="ui",module_node=child)
        bug=Defect.objects.create(project=self.p,code="BUG-1",title="QA",module_node=child)
        plan=TestPlan.objects.create(project=self.p,name="Scheduled",schedule_enabled=True,next_run_at=timezone.now())
        run=ExecutionRun.objects.create(plan=plan,status="finished")
        result=ExecutionResult.objects.create(run=run,testcase=case,testcase_version=1,status="passed")
        link=RequirementCaseLink.objects.create(requirement=req,requirement_version=1,testcase=case,testcase_version=1)
        keep=Requirement.objects.create(project=self.other,code="REQ-1",title="Separate")
        AuditLog.objects.create(actor=self.owner,action="legacy_requirement",object_type="Requirement",object_id=str(req.pk),detail={})
        AuditLog.objects.create(actor=self.owner,action="visible_requirement",object_type="Requirement",object_id=str(keep.pk),detail={})
        proof=self.proof()
        self.assertTrue(proof["soft_delete"])
        self.assertEqual({r["label"]:r["count"] for r in proof["impact"]}["功能模块"],2)
        self.assertEqual(self.delete_with(proof["confirmation"],confirm_key="wrong").status_code,400)
        self.assertEqual(self.delete_with(proof["confirmation"],runtime_stopped=False).status_code,400)
        r=self.delete_with(proof["confirmation"])
        self.assertEqual(r.status_code,200,r.content)
        self.assertTrue(r.json()["soft_delete"])
        self.assertEqual(r.json()["retained_records"],proof["total_records"])
        self.assertFalse(Project.objects.filter(pk=self.p.pk).exists())
        archived=Project.all_objects.get(pk=self.p.pk)
        self.assertIsNotNone(archived.deleted_at);self.assertIsNone(archived.active_key)
        self.assertEqual(archived.deleted_by_id,self.owner.pk)
        for model,obj in ((Requirement,req),(RequirementVersion,version),(Case,case),(Defect,bug),
                          (ProductModule,child),(TestPlan,plan),(ExecutionRun,run),(ExecutionResult,result),
                          (RequirementCaseLink,link)):
            self.assertFalse(model.objects.filter(pk=obj.pk).exists(),model)
            self.assertTrue(model.all_objects.filter(pk=obj.pk).exists(),model)
        self.assertTrue(Requirement.objects.filter(pk=keep.pk).exists())
        self.assertTrue(AuditLog.objects.filter(action="project_soft_deleted",object_id=str(self.p.pk)).exists())
        self.assertFalse(TestPlan.objects.filter(schedule_enabled=True).exists())
        from apps.executions.plans import run_due_plans
        self.assertEqual(run_due_plans(),[])
        audit=self.client.get("/api/audit-logs").json()["logs"]
        self.assertNotIn("legacy_requirement",[row["action"] for row in audit])
        self.assertNotIn("project_soft_deleted",[row["action"] for row in audit])
        self.assertIn("visible_requirement",[row["action"] for row in audit])
        self.assertNotIn(self.p.pk,[p["id"] for p in self.client.get("/api/projects/").json()["projects"]])
        self.assertEqual(self.client.get(f"/api/projects/{self.p.pk}/requirements/").status_code,404)
        self.assertEqual(self.client.get(f"/api/requirements/{req.pk}/").status_code,404)
        self.assertEqual(self.client.get(f"/api/testcases/{case.pk}/").status_code,404)
        self.assertIn(self.delete_with(proof["confirmation"]).status_code,(403,404,409))
        new=Project.objects.create(name="Fresh",key=self.p.key,owner=self.owner)
        self.assertNotEqual(new.pk,self.p.pk)
        self.assertEqual(Project.all_objects.get(pk=self.p.pk).key,new.key)
        self.assertFalse(Requirement.objects.filter(project=new).exists())

    def test_member_cannot_preview_stop_or_delete(self):
        proof=self.proof()
        self.client.force_login(self.member)
        listed=self.client.get("/api/projects/").json()["projects"]
        self.assertFalse(next(p for p in listed if p["id"]==self.p.pk)["can_delete"])
        self.assertEqual(self.client.get(self.preview).status_code,404)
        self.assertIn(self.stop_with(proof).status_code,(403,404,409))
        self.assertIn(self.delete_with(proof["confirmation"]).status_code,(403,404,409))
        self.assertTrue(Project.objects.filter(pk=self.p.pk).exists())

    def test_existing_superuser_and_actor_bound_token(self):
        admin=get_user_model().objects.create_superuser(username="system-admin",password="test-password")
        second=get_user_model().objects.create_superuser(username="other-admin",password="test-password")
        self.client.force_login(admin)
        self.assertTrue(next(p for p in self.client.get("/api/projects/").json()["projects"] if p["id"]==self.p.pk)["can_delete"])
        proof=self.proof()
        self.client.force_login(second)
        self.assertIn(self.delete_with(proof["confirmation"]).status_code,(403,409))
        self.client.force_login(admin)
        r=self.delete_with(proof["confirmation"])
        self.assertEqual(r.status_code,200,r.content)
        self.assertTrue(Project.objects.filter(pk=self.other.pk).exists())
        self.assertEqual(Project.all_objects.get(pk=self.p.pk).deleted_by_id,admin.pk)

    def test_stop_then_delete_stale_fuzz_records_and_offline_runner(self):
        ApiFuzzRun.objects.create(project=self.p,base_url="http://localhost:8000",status="running")
        ApiFuzzRun.objects.create(project=self.p,base_url="http://localhost:8000",status="running")
        other=ApiFuzzRun.objects.create(project=self.other,base_url="http://localhost:8000",status="running")
        with patch("apps.projects.project_deletion._runtime_status",return_value=("unavailable",[])):
            proof=self.proof()
            self.assertIsNone(proof["confirmation"])
            self.assertEqual(proof["tasks"][0]["count"],2)
            self.assertEqual(self.stop_with(proof,confirm=False).status_code,400)
            self.assertEqual(ApiFuzzRun.objects.filter(project=self.p,status="running").count(),2)
            stopped=self.stop_with(proof)
            self.assertEqual(stopped.status_code,200,stopped.content)
            fresh=stopped.json()
            self.assertEqual(fresh["blockers"],[])
            self.assertIsNotNone(fresh["confirmation"])
            self.assertEqual(ApiFuzzRun.objects.filter(project=self.p,status="cancelled").count(),2)
            self.assertTrue(Project.objects.filter(pk=self.p.pk).exists())  # separate operation
            other.refresh_from_db();self.assertEqual(other.status,"running")
            self.assertEqual(self.delete_with(fresh["confirmation"],runtime_stopped=False).status_code,400)
            self.assertEqual(self.delete_with(fresh["confirmation"]).status_code,200)
            self.assertEqual(ApiFuzzRun.all_objects.filter(project_id=self.p.pk,status="cancelled").count(),2)

    def test_running_worker_waits_for_exit_and_unsupported_task_not_claimed_stopped(self):
        run=ApiFuzzRun.objects.create(project=self.p,base_url="http://localhost:8000",status="running",worker_heartbeat=timezone.now())
        proof=self.proof()
        with patch("apps.projects.project_deletion.time.sleep"),patch("apps.projects.project_deletion.time.monotonic",side_effect=[0,5]):
            r=self.stop_with(proof)
        self.assertEqual(r.status_code,200,r.content)
        run.refresh_from_db();self.assertEqual(run.status,"cancelling")
        self.assertIsNone(r.json()["confirmation"])
        from apps.projects.fuzz import _worker_exited
        _worker_exited(run.pk)
        self.assertIsNotNone(self.proof()["confirmation"])

    def test_only_observed_project_runtime_sessions_are_closed(self):
        session={"kind":"browser","owner":f"p{self.p.pk}:u{self.owner.pk}","id":"a"*36}
        with patch("apps.projects.project_deletion._runtime_status",return_value=("active",[session])):
            proof=self.proof()
        self.assertTrue(proof["can_stop"])
        with patch("apps.projects.project_deletion._runtime_status",side_effect=[("active",[session]),("checked",[])]),              patch("apps.projects.project_deletion._runner_post",return_value={"ok":True}) as close:
            stopped=self.stop_with(proof)
        self.assertEqual(stopped.status_code,200,stopped.content)
        close.assert_called_once_with("/browser-sessions/"+session["id"]+"/close",session["owner"])
        self.assertIsNotNone(stopped.json()["confirmation"])
        self.assertTrue(Project.objects.filter(pk=self.p.pk).exists())

    def test_unsupported_active_environment_is_not_falsely_cancelled(self):
        from apps.projects.models import EnvRecipe
        env=EnvRecipe.objects.create(project=self.p,name="Active external environment",compose_yaml="services: {}",status="running")
        proof=self.proof()
        self.assertIsNone(proof["confirmation"])
        self.assertFalse(proof["can_stop"])
        self.assertEqual(self.stop_with(proof).status_code,200)
        env.refresh_from_db();self.assertEqual(env.status,"running")
        self.assertTrue(Project.objects.filter(pk=self.p.pk).exists())

    def test_cross_project_links_hidden_not_destroyed(self):
        req=Requirement.objects.create(project=self.p,code="REQ-1",title="QA")
        case=Case.objects.create(project=self.other,code="TC-1",title="Other",kind="api")
        cross=RequirementCaseLink.objects.create(requirement=req,requirement_version=1,testcase=case,testcase_version=1)
        r=self.delete_with(self.proof()["confirmation"])
        self.assertEqual(r.status_code,200,r.content)
        self.assertFalse(RequirementCaseLink.objects.filter(pk=cross.pk).exists())
        self.assertTrue(RequirementCaseLink.all_objects.filter(pk=cross.pk).exists())
        self.assertTrue(Case.objects.filter(pk=case.pk).exists())

    def test_preview_stale_after_new_records_or_jobs(self):
        proof=self.proof()
        Requirement.objects.create(project=self.p,code="REQ-1",title="New since preview")
        self.assertEqual(self.delete_with(proof["confirmation"]).status_code,409)
        job=RequirementReverseJob.objects.create(project=self.p,status="running")
        proof=self.proof()
        self.assertIsNone(proof["confirmation"])
        res=self.stop_with(proof)
        self.assertEqual(res.status_code,200,res.content)
        job.refresh_from_db();self.assertEqual(job.status,"cancelled")


class VisibilityModelCoverageTests(TestCase):
    def test_every_project_owned_model_declares_normal_visibility_scope(self):
        from django.apps import apps
        from django.db.models import ForeignKey
        from apps.core.project_visibility import VisibleProjectManager
        def related(model,seen=()):
            if model is Project:return True
            if model in seen:return False
            return any(related(f.remote_field.model,seen+(model,)) for f in model._meta.fields if isinstance(f,ForeignKey))
        unscoped=[m._meta.label for m in apps.get_models() if related(m) and not isinstance(m._default_manager,VisibleProjectManager)]
        self.assertEqual(unscoped,[])
