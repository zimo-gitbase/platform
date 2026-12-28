import json

from django.test import SimpleTestCase

from apps.requirements_mgmt.product_facts import build_index, operations_from_json
from apps.requirements_mgmt.prd_engine import verify_and_review_drafts


class ReviewTests(SimpleTestCase):
    def compare(self, codes, queries=None, status=200, rule=None):
        route = "/api/view"
        contract = {"openapi":"3.0.0","paths":{route:{
            "get":{"responses":dict.fromkeys(codes,{}),
                   "parameters":[{"name":"region","required":True,"in":"query"}]},
            "post":{"responses":{"401":{}}}}}}
        row = dict(method="GET",path=route,conditions=[rule] if rule else [])
        graph = {"contracts":operations_from_json(json.dumps(contract),"api.json"), "backend_routes":[row]}
        seen = dict(method="GET",path=route,status=status)
        if queries is not None:
            seen["query_keys"] = queries
        item = dict(target_ref=route,methods=["GET"],module="view",origin_key="k",
                    cross_status="backend_only" if rule else "verified_be_runtime",
                    rule=rule,evidences=[{"source_type":"runtime_api"}],acceptance_criteria="对照记录")
        index = build_index([graph],{"network":[seen]},[item],{},1)
        review = verify_and_review_drafts([item],{"fact_index":index},{})
        self.assertEqual(review["by_category"]["omission"],1)
        return item

    def test_undeclared_response_and_missing_query_are_traceable(self):
        item = self.compare(["201"],[])
        self.assertEqual(item["review_state"],"conflict")
        self.assertEqual(len(item["review_notes"]),2)
        for note in item["review_notes"]:
            self.assertEqual(len(note["fact_ids"]),2)

    def test_unknown_query_and_ranges_do_not_create_false_disagreement(self):
        for codes,query in [(["200"],None),(["2XX"],["region"]),(["default"],list("abcdefghijklmnopqrst"))]:
            item = self.compare(codes,query)
            self.assertEqual(item["review_state"],"inference")
            self.assertFalse(item["review_notes"])

    def test_same_status_does_not_confirm_the_triggering_condition(self):
        rule = dict(kind="guard",condition="level < 2",http_status=403)
        item = self.compare(["403"],status=403,rule=rule)
        self.assertEqual(item["review_state"],"unknown")
        self.assertIn("触发条件",item["review_notes"][0]["message"])
        self.assertEqual(self.compare(["200"],rule=rule)["review_state"],"conflict")
