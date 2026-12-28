import json
from pathlib import Path

from django.test import SimpleTestCase

from apps.requirements_mgmt.cross_verify import build_cross_verification, cluster_modules
from apps.requirements_mgmt.prd_engine import synthesize_requirements
from apps.requirements_mgmt.product_facts import build_index
from apps.requirements_mgmt.static_scanner import scan_repository, _extract_code_routes


class ConditionTests(SimpleTestCase):
    def test_mixed_methods_and_no_cross_handler_bleed(self):
        root = Path(__file__).resolve().parent/"discovery_lab"/"editor"
        graph = scan_repository(root)
        graph.update(source_id=1)
        report = build_cross_verification([graph], {"network":[{"method":"GET","path":"/api/query","status":200}]})
        routes = {e["method"]:e for e in report["endpoints"] if e["path"]=="/api/query"}
        self.assertEqual(set(routes),{"GET","POST"})
        self.assertEqual(routes["GET"]["rt_statuses"],[200])
        self.assertEqual(routes["POST"]["rt_statuses"],[])
        self.assertFalse(routes["POST"]["has_auth"])
        modules = cluster_modules([graph],report)
        drafts,_ = synthesize_requirements(modules,[graph],{"fullstack":root},include_unconfirmed=True)
        idx = build_index([graph],{},drafts,report,1)
        facts = {f["id"]:f for f in idx["facts"]}
        rules = [r for r in drafts if r.get("rule")]
        self.assertTrue(rules)
        for row in rules:
            self.assertEqual(row["review_state"],"unknown")
            for key in row["fact_ids"]:
                self.assertEqual(facts[key]["operation"],row["methods"][0]+" /api/query")
                self.assertEqual(facts[key]["kind"],"源码分支")
        self.assertEqual(len(rules),len({r["origin_key"] for r in rules}))
        edge = next(d for d in rules if d["rule"].get("http_status")==422)
        self.assertIn("23、24、25",edge["acceptance_criteria"])
        self.assertNotIn("422",edge["acceptance_criteria"])
        self.assertNotIn("HTTP 403",str([d["title"] for d in drafts if d.get("methods")==["POST"]]))

    def test_simple_javascript_guard_only_applies_to_its_handler(self):
        src = """router.post('/api/work', (req,res)=>{
 if (req.body.length >= 80) return res.status(400).end()
})
router.get('/api/work', (req,res)=>res.send([]))"""
        post,get = _extract_code_routes("server.js",src,src.splitlines())
        self.assertEqual(post["conditions"][0]["condition"],"req.body.length >= 80")
        self.assertFalse(get.get("conditions"))

    def test_invalid_syntax_does_not_create_branch_observations(self):
        text = '@app.get("/api/list")\ndef list_items(\n'
        self.assertFalse(_extract_code_routes("main.py",text,text.splitlines())[0].get("conditions"))
