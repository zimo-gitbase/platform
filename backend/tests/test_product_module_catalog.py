"""Shared stable identity and observed navigation; not product coverage metrics."""
from django.test import TestCase
from django.contrib.auth import get_user_model
from apps.projects.models import Project,ProductModule
from apps.projects.module_catalog import create_manual,rename_module,page_candidates,save_candidates
from apps.requirements_mgmt.services import create_requirement
from apps.testcases.services import create_testcase
from apps.defects.models import Defect

class ProductModuleTests(TestCase):
    def setUp(self):
        self.owner=get_user_model().objects.create(username="module-owner")
        self.project=Project.objects.create(name="isolated",key="MODULE",owner=self.owner)
        self.client.force_login(self.owner)
    def test_one_catalog_id_rename_preserves_all_three_assets(self):
        root=create_manual(self.project,"Discovery")
        child=create_manual(self.project,"Details",root.pk)
        req=create_requirement(self.project,"Independent requirement","content",user=self.owner,module=child.path)
        case=create_testcase(self.project,"Independent test",user=self.owner,requirement=req)
        defect=Defect.objects.create(project=self.project,code="BUG-001",title="Independent defect",module=child.path,module_node=child)
        self.assertEqual([req.module_node_id,case.module_node_id,defect.module_node_id],[child.pk]*3)
        rename_module(self.project,root.pk,"Explore")
        for item in (req,case,defect):
            item.refresh_from_db()
            self.assertEqual(item.module_node_id,child.pk)
            self.assertEqual(item.module,"Explore/Details")
        result=self.client.get(f"/api/projects/{self.project.pk}/product-modules").json()
        self.assertEqual(len(result["modules"]),2)
    def test_navigation_hierarchy_siblings_same_url_and_pending(self):
        def page(key,heading,url,dialog=False):
            return dict(page_key=key*24,headings=[heading],url=url,dialog=dialog)
        a=page("a","Root","http://localhost/")
        b=page("b","Child","http://localhost/")
        c=page("c","Sibling","http://localhost/")
        d=page("d","Modal","http://localhost/",True)
        def event(before,after,role="tab"):
            return dict(action="click",status="performed",from_page=before,to_page=after,
                control={"role":role,"tag":"button","region":"tablist","label":after["headings"][0]})
        rows=page_candidates({"root_observation":a,"events":[event(a,b),event(b,c),event(c,d,"button")]})
        self.assertEqual(rows[1]["parent_key"],rows[0]["stable_key"])
        self.assertEqual(rows[2]["parent_key"],rows[0]["stable_key"])
        self.assertEqual(rows[3]["kind"],"pending")
        saved=save_candidates(self.project,rows)
        second=save_candidates(self.project,rows)
        self.assertEqual([m.pk for m in saved],[m.pk for m in second])
        self.assertEqual(saved[-1].parent.kind,"pending")
    def test_global_button_nested_tab_groups_and_retained_navigation(self):
        def page(k,name,url):
            return {"page_key":k*24,"primary_headings":[name],"headings":[name],"title":name,"url":url}
        a=page("a","Home","http://localhost/")
        b=page("b","Workspace","http://localhost/work")
        c=page("c","Projects","http://localhost/work")
        d=page("d","Project detail","http://localhost/work")
        e=page("e","Activity","http://localhost/work")
        def event(src,dest,role,group,scope="content",tag="button"):
            return {"action":"click","status":"performed","from_page":src,"to_page":dest,
                "control":{"role":role,"region":"nav","nav_scope":scope,"tag":tag,
                    "group_key":group,"label":dest["title"]}}
        graph=[event(a,b,"button","header","global"),event(b,c,"tab","outer","tablist"),
               event(c,d,"tab","inner","tablist"),event(d,e,"tab","inner","tablist")]
        rows=page_candidates({"root_observation":a,"events":[],"navigation_events":graph})
        by_name={r["name"]:r for r in rows}
        self.assertIsNone(by_name["Workspace"]["parent_key"])
        self.assertEqual(by_name["Projects"]["parent_key"],by_name["Workspace"]["stable_key"])
        self.assertEqual(by_name["Project detail"]["parent_key"],by_name["Projects"]["stable_key"])
        self.assertEqual(by_name["Activity"]["parent_key"],by_name["Projects"]["stable_key"])
        self.assertFalse(by_name["Activity"]["evidence"]["observation_limits"]["full_coverage_verified"])
    def test_inferred_same_url_navigation_requires_changed_content_and_gate_is_not_parent(self):
        def obs(key,selection,signature,dialog=False,label=""):
            return {"page_key":key*24,"url":"http://localhost/","primary_headings":["Product"],
                    "nav_selection":[{"group_key":"navigation","label":selection}],
                    "content_signature":signature,"dialog":dialog,"dialog_label":label}
        gate=obs("a","Overview","gate",True,"Connect")
        first=obs("b","Overview","overview")
        second=obs("c","Inventory","inventory")
        unchanged=obs("d","Settings","inventory")
        modal=obs("e","Inventory","preferences",True,"Preferences")
        def event(src,dest,label,group=False):
            control={"tag":"button","label":label,"nav_scope":"global" if group else "content"}
            if group:control["inferred_nav_group"]="navigation"
            return {"action":"click","status":"performed","from_page":src,"to_page":dest,"control":control}
        rows=page_candidates({"root_observation":gate,"navigation_events":[
            event(gate,first,"Continue"),event(first,second,"Inventory",True),
            event(second,unchanged,"Settings",True),event(second,modal,"Preferences")]})
        names={r["name"]:r for r in rows}
        self.assertEqual(names["Connect"]["kind"],"pending")
        self.assertIsNone(names["Overview"]["parent_key"])
        self.assertIsNone(names["Inventory"]["parent_key"])
        self.assertEqual(names["Settings"]["kind"],"pending")
        self.assertEqual(names["Preferences"]["kind"],"pending")
        self.assertEqual(names["Preferences"]["parent_key"],names["Inventory"]["stable_key"])
    def test_distinct_panel_subviews_promote_existing_id_and_preserve_assets(self):
        root={"page_key":"a"*24,"url":"http://localhost/","primary_headings":["Account"],"dialog":False}
        def pane(key,label,content):
            return {"page_key":key*24,"panel_key":"b"*24,"url":root["url"],"dialog":True,"dialog_label":"Workspace",
                    "panel_selection":[{"group_key":"pane","label":label}],"panel_content_signature":content}
        x=pane("c","Profile","profile");y=pane("d","Permissions","permissions")
        opened={"action":"click","status":"performed","from_page":root,"to_page":x,
                "control":{"label":"Workspace","tag":"button","nav_scope":"content"}}
        switched={"action":"click","status":"performed","from_page":x,"to_page":y,
                  "control":{"label":"Permissions","tag":"button","panel_tab_group":"pane"}}
        before=save_candidates(self.project,page_candidates({"root_observation":root,"navigation_events":[opened]}))
        pending=next(n for n in before if n.stable_key=="page:"+"b"*24)
        self.assertEqual(pending.kind,"pending")
        req=create_requirement(self.project,"Linked requirement","content",user=self.owner,module=pending.path)
        # Only the actual selected tab plus distinct rendered content counts.
        unchanged={**y,"panel_content_signature":"profile"}
        weak=page_candidates({"root_observation":root,"navigation_events":[opened,{**switched,"to_page":unchanged}]})
        self.assertEqual(next(n for n in weak if n["stable_key"]==pending.stable_key)["kind"],"pending")
        after=save_candidates(self.project,page_candidates({"root_observation":root,"navigation_events":[opened,switched]}))
        promoted=next(n for n in after if n.stable_key==pending.stable_key)
        self.assertEqual(promoted.pk,pending.pk)
        self.assertEqual(promoted.kind,"page")
        self.assertEqual(promoted.path,"Account/Workspace")
        self.assertEqual({n.path for n in after if n.parent_id==promoted.pk},{"Account/Workspace/Profile","Account/Workspace/Permissions"})
        req.refresh_from_db();self.assertEqual(req.module_node_id,promoted.pk);self.assertEqual(req.module,promoted.path)
        repeat=save_candidates(self.project,page_candidates({"root_observation":root,"navigation_events":[opened,switched]}))
        self.assertEqual({n.pk for n in after},{n.pk for n in repeat})
    def test_exact_legacy_observation_preserves_module_id(self):
        old={"page_key":"a"*24,"headings":["Original"],"url":"http://localhost/"}
        first=save_candidates(self.project,page_candidates({"root_observation":old}))[0]
        req=create_requirement(self.project,"Req","content",user=self.owner,module=first.path)
        new={**old,"page_key":"b"*24,"legacy_page_key":"a"*24,"primary_headings":["Original"]}
        second=save_candidates(self.project,page_candidates({"root_observation":new}))[0]
        self.assertEqual(first.pk,second.pk)
        self.assertEqual(second.stable_key,"page:"+"b"*24)
        req.refresh_from_db();self.assertEqual(req.module_node_id,first.pk)
        self.assertEqual(ProductModule.objects.filter(project=self.project).count(),1)
    def test_cross_project_module_rejected(self):
        other=Project.objects.create(name="second",key="OTHER",owner=self.owner)
        foreign=create_manual(other,"Not mine")
        req=create_requirement(self.project,"Req","content",user=self.owner)
        r=self.client.post(f"/api/projects/{self.project.pk}/set-module",{"kind":"requirement","id":req.pk,"module_id":foreign.pk},content_type="application/json")
        self.assertEqual(r.status_code,400)
        req.refresh_from_db();self.assertIsNone(req.module_node_id)
