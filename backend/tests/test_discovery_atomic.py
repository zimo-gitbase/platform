from unittest.mock import patch
from django.test import TestCase
from django.contrib.auth import get_user_model
from apps.projects.models import Project,ProductModule,ProjectMember
from apps.requirements_mgmt.discovery.atomic import atomic_candidates,save_reviewed
from apps.requirements_mgmt.discovery.views import discovery_command
from apps.requirements_mgmt.models import Requirement,RequirementEvidence,RequirementReviewIssue

class AtomTests(TestCase):
    def setUp(self):
        self.user=get_user_model().objects.create(username="tester")
        self.project=Project.objects.create(key="AT",name="Independent",owner=self.user)
        self.a=ProductModule.objects.create(project=self.project,name="Catalog",path="Catalog",kind="page",stable_key="page:"+"a"*24)
        self.b=ProductModule.objects.create(project=self.project,name="Detail",parent=self.a,path="Catalog/Detail",kind="page",stable_key="page:"+"b"*24)
        self.state={"session_id":"id","revision":5}
        self.src={"source_id":1,"role":"backend","file":"service.py","line":4,"symbol":"view","sha256":"1"*64,"commit":"2"*40}
        self.action={"sequence":1,"action":"click","status":"performed","control":{"label":"Open"},
            "before":{"page_key":"a"*24,"revision":4,"render_settled":True,"screenshot_sha256":"3"*64},
            "after":{"page_key":"b"*24,"revision":5,"render_settled":True},
            "handlers":[{"source":self.src}],"component_flow":{"rules":[{"condition":"amount > 4","branch":True,"effect":"提前返回","kind":"branch","source":self.src},
                {"condition":"unknown","effect":"调用 f()","source":self.src}]},
            "requests":[{"basis":"trusted_event_initiator","request_id":"r1","method":"GET","path":"/detail","status":200,
                "implementation":{"source":self.src},"backend_flow":{"rules":[{"condition":"count == 0","branch":True,"effect":"返回 HTTP 404",
                    "kind":"http_response","status":404,"source":self.src}],"database":[]}}]}
        self.trace={"actions":[self.action],"snapshots":[{"source_id":1,"version":"3"*64}],"gaps":[]}
    def test_candidates_no_history_and_idempotent_explicit_save(self):
        report=atomic_candidates(self.project,self.state,self.trace)
        self.assertFalse(report["complete"])
        self.assertEqual({c["kind"] for c in report["candidates"]},{"navigation","frontend_branch","backend_branch"})
        self.assertEqual(Requirement.objects.count(),0)
        self.assertTrue(any(g["reason"]=="effect_only_internal_call" for g in report["gaps"]))
        selected=[c["origin_key"] for c in report["candidates"]]
        first=save_reviewed(self.project,self.user,report,selected)
        self.assertEqual(len(first["created"]),3)
        self.assertTrue(RequirementEvidence.objects.filter(source_type="runtime_api").exists())
        self.assertEqual(RequirementReviewIssue.objects.count(),3)
        req=Requirement.objects.get(origin_key=selected[0])
        req.title="Reviewed manually";req.save(update_fields=["title"])
        again=save_reviewed(self.project,self.user,report,selected)
        self.assertEqual(len(again["existing"]),3)
        self.assertEqual(Requirement.objects.get(pk=req.pk).title,"Reviewed manually")
        self.assertEqual(req.module_node_id,self.a.pk)
        self.assertEqual(atomic_candidates(self.project,self.state,self.trace)["fingerprint"],report["fingerprint"])
    def test_unknown_source_page_never_auto_assigns(self):
        self.action["before"]["page_key"]="c"*24
        report=atomic_candidates(self.project,self.state,self.trace)
        self.assertFalse(report["candidates"]);self.assertEqual(report["gaps"][0]["reason"],"page_module_not_confirmed")
    def test_api_stale_wrong_scope_and_explicit_confirmation(self):
        viewer=get_user_model().objects.create(username="viewer")
        ProjectMember.objects.create(project=self.project,user=viewer,role="viewer")
        with patch("apps.requirements_mgmt.discovery.views.browser_command",return_value=({"state":self.state},200)),patch("apps.requirements_mgmt.discovery.views.SourceIndex.for_project"),patch("apps.requirements_mgmt.discovery.views.link_actions",return_value=self.trace):
            body={"session_id":"id","revision":5}
            def call(cmd,who=self.user,**extras):
                return discovery_command(self.project.pk,who.pk,cmd,{**body,**extras})
            self.assertEqual(call("atomic-preview",viewer)[1],403)
            self.assertEqual(call("atomic-preview",revision=4)[1],409)
            result,code=call("atomic-preview");self.assertEqual(code,200)
            keys=[c["origin_key"] for c in result["candidates"]]
            self.assertEqual(call("atomic-save",fingerprint=result["fingerprint"],selected=keys)[1],403)
            self.assertEqual(call("atomic-save",confirm=True,fingerprint="stale",selected=keys)[1],409)
            self.assertEqual(call("atomic-save",confirm=True,fingerprint=result["fingerprint"],selected=["unknown"])[1],400)
            self.assertEqual(call("atomic-save",confirm=True,fingerprint=result["fingerprint"],selected=keys)[1],200)


    def test_real_schema_declaration_requires_explicit_technical_module(self):
        self.trace["sql_schema_inventory"]=[{"source_id":1,"table":"public.item","declarations":[
            {"kind":"column","field":"name","type":"varchar(24)","constraints":{"not_null":True},"source":self.src},
            {"kind":"unique_index","fields":["name"],"conditional":True,"source":self.src}
        ]}]
        self.trace["sql_unlinked_tables"]=[{"source_id":1,"table":"public.item","declarations":2}]
        self.assertFalse(any(c["kind"]=="sql_technical" for c in atomic_candidates(self.project,self.state,self.trace)["candidates"]))
        with self.assertRaises(ValueError):atomic_candidates(self.project,self.state,self.trace,self.a.pk)
        tech=ProductModule.objects.create(project=self.project,name="Database",path="Database",kind="technical",stable_key="manual:database")
        report=atomic_candidates(self.project,self.state,self.trace,tech.pk)
        candidates=[c for c in report["candidates"] if c["kind"]=="sql_technical"]
        self.assertEqual(len(candidates),2)
        self.assertTrue(all(c["module_id"]==tech.pk and c["evidence_basis"]=="technical_sql_declaration" for c in candidates))
        self.assertTrue(all(e["source_type"]=="doc_config" for c in candidates for e in c["evidences"]))
        result=save_reviewed(self.project,self.user,report,[c["origin_key"] for c in candidates])
        self.assertEqual(len(result["created"]),2)
        self.assertFalse(RequirementEvidence.objects.filter(source_type="runtime_state").exists())

    def test_master_trace_is_scoped_and_paginated(self):
        from apps.aimaster.harness import MasterSession,_execute_with_gate
        sess=MasterSession("test",self.project.pk,"trace",operator_id=self.user.pk)
        bound={"table":"records","declarations":[{"kind":"column"} for _ in range(20)]}
        action={"sequence":8,"requests":[],"handlers":[],"component_flow":{"functions":[],"calls":[],"rules":[]},
                "static_database_links":[{"schema":bound,"status":"candidate"}]}
        trace={"ok":True,"actions":[action for _ in range(8)],"gaps":[],"sql_schema_inventory":[]}
        with patch("apps.requirements_mgmt.discovery.views.discovery_command",return_value=(trace,200)) as call:
            result=_execute_with_gate(sess,"trace","browser_requirements_trace",{"session_id":"id","revision":5,"page":2})
        call.assert_called_once()
        self.assertEqual(call.call_args.args[:3],(self.project.pk,self.user.pk,"trace"))
        self.assertEqual(result["total_actions"],8)
        self.assertEqual(len(result["actions"]),3)
        linked=result["actions"][0]["static_database_links"][0]["schema"]
        self.assertEqual(linked["declaration_count"],20)
        self.assertEqual(len(linked["declarations"]),12)
