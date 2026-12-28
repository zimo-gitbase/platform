"""Regression checks of transport observations and source expectations, not target answers."""
from django.test import SimpleTestCase

from apps.requirements_mgmt.cross_verify import build_cross_verification
from apps.requirements_mgmt.product_facts import build_index
from apps.requirements_mgmt.proposition_review import review_claims


def route(path="/records", method="GET", **extra):
    return {"path":path,"method":method,"file_path":"views.py","line_number":2,**extra}


def contract(path="/records", **extra):
    return {"path":path,"method":"GET","file_path":"spec.json","responses":["200"],"required_query":[],**extra}


def obs(**extra):
    return {"method":"GET","path":"/records","status":200,"same_origin":True,
            "request_id":"r1","outcome":"response",**extra}


def draft(**extra):
    return {"target_ref":"/records","methods":["GET"],"module":"records","origin_key":"k",
            "cross_status":"verified_be_runtime","evidences":[{"file_path":"views.py","line_number":2,"source_id":1}],**extra}


class EvidenceOutcomes(SimpleTestCase):
    def test_each_observed_response_retains_its_own_fields_and_verification_state(self):
        g={"source_id":1,"backend_routes":[route()]}
        rows=[obs(response_keys=["first"],body_capture="keys_only"),
              obs(request_id="r2",response_keys=["second"],body_capture="keys_only"),
              obs(request_id="r3",response_keys=["ignored"],body_capture="unavailable")]
        ep=build_cross_verification([g],{"network":rows})["endpoints"][0]
        self.assertEqual(ep["rt_response_keys"],["first","second"])
        self.assertEqual(ep["rt_response_keys_semantics"],"union_of_observed_key_names_only")
        self.assertEqual([r.get("response_keys") for r in ep["runtime_observations"]],[["first"],["second"],None])
        self.assertFalse(ep["business_verified"])
        self.assertTrue(all(not r["rule_verified"] for r in ep["runtime_observations"]))

    def test_external_and_transport_failed_records_do_not_supply_success_codes(self):
        g={"source_id":1,"backend_routes":[route()]}
        rt={"network":[obs(same_origin=False),obs(request_id="r2",outcome="transport_failure"),
                       obs(request_id="r3",status=500,outcome="response")]}
        ep=build_cross_verification([g],rt)["endpoints"][0]
        self.assertNotIn("verified", ep["status"])
        self.assertEqual(ep["rt_statuses"],[])
        d=draft()
        fs=build_index([g],rt,[d],{},1)["facts"]
        self.assertTrue(all(f["http_status"] is None for f in fs if f["kind"]=="网络观察"))
        self.assertFalse(d["evidence_assessment"]["business_verified"])

    def test_contract_revision_alternatives_are_not_conflicts_if_any_allows_status(self):
        gs=[{"source_id":1,"commit":rev,"backend_routes":[route()],
             "contracts":[contract(responses=[status])]} for rev,status in (("v1","201"),("v2","200"))]
        rt={"network":[obs()]}
        ep=build_cross_verification(gs,rt)["endpoints"][0]
        self.assertNotEqual(ep["status"],"conflict")
        self.assertEqual(ep["runtime_contract_findings"][0]["category"],"scenario_gap")
        rt={"network":[obs(deployment_source_id=1,deployment_commit="v1")]}
        ep=build_cross_verification(gs,rt)["endpoints"][0]
        self.assertEqual(ep["status"],"conflict")
        row=ep["runtime_contract_findings"][0]
        self.assertEqual([s["commit"] for s in row["contract_sources"]],["v1"])
        self.assertEqual((row["request_id"],row["request_ordinal"]),("r1",1))

    def test_query_missing_is_a_gap_unless_both_sides_complete(self):
        for complete,contract_complete,expected in ((None,True,"scenario_gap"),(False,True,"scenario_gap"),
                        (True,False,"scenario_gap"),(True,True,"contradiction")):
            g={"source_id":1,"backend_routes":[route()],
               "contracts":[contract(required_query=["region"],query_contract_complete=contract_complete)]}
            rt={"network":[obs(query_keys=[],query_keys_complete=complete)]}
            report=build_cross_verification([g],rt)
            ep=report["endpoints"][0]
            self.assertEqual(ep["runtime_contract_findings"][0]["category"],expected)
            d=draft(cross_status=ep["status"])
            index=build_index([g],rt,[d],report,3)
            findings=review_claims([d],index)
            self.assertEqual(any(x["category"]=="contradiction" for x in findings),expected=="contradiction")
            self.assertEqual(len(findings[-1]["fact_ids"]),2)

    def test_different_literal_contract_path_is_not_the_observed_route(self):
        g={"source_id":1,"backend_routes":[route("/records/<int:id>")],
           "contracts":[contract("/records/789",responses=["201"])]}
        rt={"network":[obs(path="/records/{id}",path_template="/records/{int}")]}
        report=build_cross_verification([g],rt)
        ep=next(x for x in report["endpoints"] if x["method"]=="GET")
        self.assertFalse(ep["runtime_contract_findings"])
        d=draft(target_ref="/records/{param}")
        idx=build_index([g],rt,[d],report,2)
        self.assertFalse(any(i["category"]=="contradiction" for i in review_claims([d],idx)))
        net=next(f for f in idx["facts"] if f["kind"]=="网络观察")
        self.assertFalse(net["comparable_contract_ids"])

    def test_matching_http_is_not_condition_execution_and_source_wrapper_is_versioned(self):
        guard={"kind":"guard","condition":"amount < 0","line_number":8,"outcome_line":9,"http_status":422,
               "status_evidence":[{"file_path":"common.py","line_number":3,"kind":"helper_return"}]}
        g={"source_id":1,"commit":"test-rev","digests":{"views.py":"view-digest","common.py":"wrapper-digest"},
           "backend_routes":[route(conditions=[guard])]}
        rt={"network":[obs(status=422,outcome="http_error"),obs(status=200,request_id="r2")]}
        report=build_cross_verification([g],rt)
        d=draft(rule=guard,cross_status="backend_only",evidences=[{"file_path":"views.py","line_number":8,"source_id":1}])
        idx=build_index([g],rt,[d],report,2)
        facts={f["id"]:f for f in idx["facts"]}
        f=facts[d["direct_fact_ids"][0]]
        self.assertEqual(f["expected_outcome"]["outcome"],{"type":"http_status","value":422})
        self.assertEqual([a["file_version"] for a in f["outcome_anchors"]],["view-digest","view-digest","wrapper-digest"])
        self.assertEqual([x["relation"] for x in f["related_runtime_outcomes"]],
                         ["matching_http_status_only","different_outcome_not_a_contradiction"])
        self.assertTrue(all(x["trigger_execution"]=="unknown" for x in d["related_runtime_outcomes"]))
        self.assertEqual(d["review_state"],"unknown")
        self.assertEqual(len(d["fact_ids"]),1)

    def test_service_symbolic_origins_retain_precise_snapshot_but_not_execution(self):
        nested={"state":"symbolic_origin","expression":"limit","source_anchors":[
            {"file_path":"service.py","line_number":18,"end_line":18,"function":"resolve"}]}
        service={"kind":"service_return","detail":"Source return", "file_path":"views.py","line_number":7,
                 "condition":"limit > 0","condition_sources":[{"file_path":"other.py","line_number":3,
                     "expression":"limit > 0","polarity":True,"origin":nested}],
                 "dataflow":nested,"field_origins":{"limit":nested}}
        g={"source_id":"repo","commit":"v1","digests":{"views.py":"v","service.py":"s","other.py":"o"},
           "backend_routes":[route(service_facts=[service])]}
        result=build_index([g],{},[],{},2)
        f=next(f for f in result["facts"] if f["kind"]=="服务源码观察")
        self.assertEqual(f["execution_state"],"unknown")
        self.assertFalse(f["business_verified"])
        self.assertEqual(f["dataflow"]["source_anchors"][0]["file_version"],"s")
        self.assertEqual(f["condition_sources"][0]["file_version"],"o")
        self.assertEqual(f["condition_sources"][0]["origin"]["source_anchors"][0]["source_version"],"v1")
        other=build_index([dict(g,digests={**g["digests"],"service.py":"changed"})],{},[],{},2)
        nf=next(x for x in other["facts"] if x["id"]==f["id"])
        self.assertNotEqual(f["version"],nf["version"])

    def test_many_responses_keep_comparison_classes_and_report_truncation(self):
        guard={"kind":"guard","condition":"amount < 0","line_number":8,"outcome_line":9,"http_status":422}
        g={"source_id":1,"commit":"rev","digests":{"views.py":"digest"},
           "backend_routes":[route(conditions=[guard])]}
        rt={"network":[obs(status=200,request_id=f"r{i}") for i in range(40)] +
                      [obs(status=422,outcome="http_error",request_id="rejected")]}
        report=build_cross_verification([g],rt)
        d=draft(rule=guard,cross_status="backend_only",evidences=[{"file_path":"views.py","line_number":8,"source_id":1}])
        idx=build_index([g],rt,[d],report,2)
        f=next(f for f in idx["facts"] if f["kind"]=="源码分支")
        self.assertEqual(f["related_runtime_outcome_count"],41)
        self.assertEqual(len(f["related_runtime_outcomes"]),12)
        self.assertTrue(f["related_runtime_outcomes_truncated"])
        self.assertEqual(f["related_runtime_outcome_counts"]["matching_http_status_only"],1)
        self.assertTrue(any(r["relation"]=="matching_http_status_only" for r in f["related_runtime_outcomes"]))
        self.assertTrue(d["related_runtime_outcomes_truncated"])
