import re

from django.test import SimpleTestCase

from apps.requirements_mgmt.cross_verify import cluster_modules
from apps.requirements_mgmt.prd_engine import assemble_prd_markdown, synthesize_requirements


class VolumeTests(SimpleTestCase):
    def test_all_groups_and_operations_reach_detail_and_trace_index(self):
        paths = [f"/api/group{i}/item{j}" for i in range(31) for j in range(5)]
        paths.extend(f"/api/large/action{j}" for j in range(70))
        report = {"endpoints":[dict(method="GET",be_methods=["GET"],path=path,status="backend_only")
                               for path in paths]}
        modules = cluster_modules([],report)
        drafts,mode = synthesize_requirements(modules,[],{},include_unconfirmed=True)
        self.assertEqual(len(modules),32)
        self.assertEqual(len(drafts),225)
        self.assertEqual({d["target_ref"] for d in drafts},set(paths))
        self.assertEqual(len({d["origin_key"] for d in drafts}),len(paths))
        doc = assemble_prd_markdown("isolated",[],"",[],report,modules,drafts,{},[],include_unconfirmed=True)
        self.assertEqual(len(re.findall(r"^#### REQ-",doc,re.M)),225)
        self.assertEqual(len(re.findall(r"^\| REQ-",doc.split("## 7. 附录")[1],re.M)),225)
