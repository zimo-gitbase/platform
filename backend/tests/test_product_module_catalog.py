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
    def test_cross_project_module_rejected(self):
        other=Project.objects.create(name="second",key="OTHER",owner=self.owner)
        foreign=create_manual(other,"Not mine")
        req=create_requirement(self.project,"Req","content",user=self.owner)
        r=self.client.post(f"/api/projects/{self.project.pk}/set-module",{"kind":"requirement","id":req.pk,"module_id":foreign.pk},content_type="application/json")
        self.assertEqual(r.status_code,400)
        req.refresh_from_db();self.assertIsNone(req.module_node_id)
