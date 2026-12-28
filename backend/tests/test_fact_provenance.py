"""Isolated regression checks of evidence semantics. These are not product requirements."""
import json

from django.test import SimpleTestCase

from apps.requirements_mgmt.product_facts import build_index, operations_from_json, test_references as scan_test_calls
from apps.requirements_mgmt.proposition_review import review_claims


def claim(**values):
    return dict(dict(module="items", origin_key="one", methods=["GET"], target_ref="/items",
                     evidences=[], cross_status="verified_be_runtime"), **values)


def source(sid, commit, **more):
    return dict(source_id=sid, commit=commit, **more)


def route(method="GET", **values):
    return dict(dict(file_path="app.py", line_number=4, method=method, path="/items"), **values)


def spec(method="GET", response="200", **more):
    return dict(dict(method=method, path="/items", file_path="openapi.json",
                     summary="", responses=[response], required_query=[]), **more)


def net(**more):
    return dict(dict(method="GET", path="/items", status=200), **more)


def assess(graphs, runtime=None, candidate=None, report=None, run=1):
    row = claim() if candidate is None else candidate
    idx = build_index(graphs, runtime or {}, [row], report or {}, run)
    issues = review_claims([row], idx)
    return row, {f["id"]: f for f in idx["facts"]}, issues, idx


class ProvenanceTests(SimpleTestCase):
    def test_typed_branch_owns_its_source_revision_operation_and_outcome(self):
        rule = dict(kind="guard", condition="length > limit", http_status=422, line_number=8, outcome_line=9)
        gs = [source(s, rev, backend_routes=[route(conditions=[rule]), route("POST", conditions=[rule])])
              for s, rev in (("left", "new"), ("left", "old"), ("right", "new"))]
        ev = dict(file_path="app.py", line_number=8, source_id="left", commit="new")
        item, fs, _, _ = assess(gs, candidate=claim(rule=rule, evidences=[ev]))
        self.assertEqual(len(item["direct_fact_ids"]), 1)
        f = fs[item["direct_fact_ids"][0]]
        self.assertEqual((f["source_id"], f["source_version"], f["method"]), ("left","new","GET"))
        self.assertFalse(item["evidence_assessment"]["business_verified"])
        self.assertEqual(item["review_state"], "unknown")
        for stale in (dict(ev, commit="missing"), dict(ev, method="POST"), dict(ev, file_path="other.py")):
            item, _, _, _ = assess(gs, candidate=claim(rule=rule, evidences=[stale]))
            self.assertEqual(item["fact_ids"], [])
        item, _, _, _ = assess(gs, candidate=claim(rule=rule,evidences=[dict(file_path="app.py",line_number=8)]))
        self.assertFalse(item["direct_fact_ids"])
        self.assertEqual({x["relation"] for x in item["fact_links"]},{"ambiguous_source"})
        item, _, _, _ = assess(gs, candidate=claim(rule=dict(rule, outcome_line=10), evidences=[ev]))
        self.assertFalse(item["fact_ids"])

    def test_frontend_call_chain_is_navigable_but_not_runtime_evidence(self):
        chain=[dict(file_path="Page.tsx",line_number=12,snippet="onClick={items}"),
               dict(file_path="api.ts",line_number=20,snippet="fetch(path)")]
        g=source(2,"abc", frontend_calls=[route(file_path="Page.tsx",line_number=12,call_chain=chain)],
                 digests={"Page.tsx":"page-sha","api.ts":"api-sha"})
        ev=dict(file_path="api.ts",line_number=20,source_id=2,file_version="api-sha")
        d, fs, _, _=assess([g],candidate=claim(evidences=[ev]))
        f = fs[d["direct_fact_ids"][0]]
        self.assertEqual(f["kind"],"前端调用")
        self.assertEqual(f["call_chain"][1]["file_version"],"api-sha")
        self.assertNotIn("fetch(path)",str(f))
        changed=dict(g,digests=dict(g["digests"], **{"api.ts":"wrapper-v2"}))
        _, changed_facts, _, _=assess([changed])
        self.assertEqual(f["file_version"],changed_facts[f["id"]]["file_version"])
        self.assertNotEqual(f["version"],changed_facts[f["id"]]["version"])
        self.assertEqual(f["version_kind"],"call_chain")
        self.assertEqual(d["review_state"],"unknown")
        d, _, _, _=assess([g],candidate=claim(evidences=[dict(ev,file_version="stale")]))
        self.assertFalse(d["direct_fact_ids"])

    def test_test_titles_and_file_context_are_never_direct_proof(self):
        g=source(1,"abc",files=[dict(file_path="ui.tsx",ui_labels=["Open","Delete"])],
                 tests=[dict(file_path="test_api.py",line_number=2,name="test_deletes")],
                 test_references=[dict(file_path="test_api.py",line_number=5,method="GET",path="/items")])
        a, _, _, _=assess([g],candidate=claim(methods=[],target_ref="module:Open",
                             evidences=[dict(file_path="ui.tsx",line_number=1,source_id=1)]))
        self.assertEqual({l["relation"] for l in a["fact_links"]},{"module_context"})
        self.assertFalse(a["direct_fact_ids"])
        b, _, _, i=assess([g])
        self.assertEqual(b["evidence_assessment"]["coverage_kind"],"reference_only")
        self.assertEqual(b["review_state"],"unknown")
        self.assertEqual(i["link_summary"]["unlinked_by_kind"]["测试定义"],1)

    def test_test_reference_requires_executable_syntax_and_retains_owner(self):
        text = """def test_something():
    'client.get("/fake")'
    self.client.get('/real?field=value')
    def helper():
        api.post('/nested')
"""
        calls=scan_test_calls(text,"test_a.py")
        self.assertEqual([x["path"] for x in calls],["/real","/nested"])
        self.assertEqual(calls[0]["test_owner"]["line_number"],1)
        self.assertNotIn("test_owner",calls[1])

    def test_request_context_requires_matching_event_not_a_reused_label(self):
        r=net(request_id="r1",action_id="a1",action_kind="ui_click",association="time_window",outcome="response")
        req=dict(method="GET",path="/items",request_id="r1",status=200,outcome="response")
        tr=dict(from_sig="before",to_sig="after",action_id="a1",action="open",state_change="visible_state",apis=[req])
        runtime=dict(network=[r],transitions=[tr,dict(tr,action_id="a2"),dict(tr,apis=[dict(req,status=204)])],
                     ax=[dict(signature="before"),dict(signature="after")])
        item, fs, _, _=assess([],runtime)
        state_refs=[fs[x["fact_id"]] for x in item["fact_links"] if fs[x["fact_id"]]["kind"]=="状态观察"]
        self.assertEqual([(f["action_id"],f["http_status"]) for f in state_refs],[("a1",200)])
        self.assertEqual({fs[i]["kind"] for i in item["direct_fact_ids"]},{"网络观察"})
        ev=dict(from_sig="before",to_sig="after",action_id="a1",request_id="r1",state_change="visible_state",
                http_status=200)
        item,fs,_,_=assess([],runtime,claim(evidences=[ev]))
        self.assertEqual([fs[i]["http_status"] for i in item["direct_fact_ids"] if fs[i]["kind"]=="状态观察"],[200])
        self.assertFalse(item["evidence_assessment"]["business_verified"])

    def test_method_path_ambiguity_does_not_conflate_operations(self):
        g=source(2,"a",backend_routes=[route()],contracts=[spec(response="404")])
        report={"endpoints":[dict(path="/items",method="GET",path_ambiguous=True)]}
        d,_,issues,_=assess([g],{"network":[net()]},candidate=claim(evidences=[route()]),report=report)
        self.assertFalse(d["direct_fact_ids"])
        self.assertFalse(any(i["category"]=="contradiction" for i in issues))

    def test_partial_query_lists_and_transport_failures_prove_no_absence(self):
        g=source(1,"abc",backend_routes=[route()],contracts=[spec(required_query=["region"])])
        for complete in (False,None):
            d,_,issues,_=assess([g],{"network":[net(query_keys=[],query_keys_complete=complete)]})
            self.assertFalse(any(i["category"]=="contradiction" for i in issues))
        d,fs,issues,_=assess([g],{"network":[net(query_keys=[],query_keys_complete=True)]})
        finding=next(i for i in issues if i["category"]=="contradiction")
        self.assertEqual({fs[j]["kind"] for j in finding["fact_ids"]},{"网络观察","接口契约"})
        self.assertEqual(d["review_state"],"conflict")
        d,_,issues,_=assess([g],{"network":[net(status=None,outcome="transport_failure")]})
        self.assertNotEqual(d["review_state"],"inference")
        self.assertFalse(any(i["category"]=="contradiction" for i in issues))

    def test_competing_contracts_are_not_silently_selected(self):
        versions=[source("contract",rev,contracts=[spec(response=status)]) for rev,status in (("v1","201"),("v2","200"))]
        d,fs,issues,_=assess(versions,{"network":[net()]})
        self.assertNotEqual(d["review_state"],"conflict")
        note=next(x for x in issues if "适用版本" in x["description"])
        self.assertEqual({fs[j]["source_version"] for j in note["fact_ids"] if fs[j]["kind"]=="接口契约"},{"v1","v2"})
        d,fs,issues,_=assess(versions,{"network":[net(deployment_source_id="contract",deployment_commit="v1")]})
        finding=next(x for x in issues if x["category"]=="contradiction")
        self.assertEqual({fs[j]["source_version"] for j in finding["fact_ids"] if fs[j]["kind"]=="接口契约"},{"v1"})
        d,_,issues,_=assess(versions,{"network":[net(deployment_source_id="contract",deployment_commit="v9")]})
        self.assertFalse(any(i["category"]=="contradiction" for i in issues))

    def test_source_and_observation_versions_have_distinct_meanings(self):
        a=source(7,"commit",backend_routes=[route()],digests={"app.py":"file1"})
        b=dict(a,digests={"app.py":"file2"})
        old=assess([a],{"network":[net(request_id="r1",query_keys=["field"])]})[1]
        new=assess([b],{"network":[net(request_id="r1",query_keys=[])]})[1]
        for kind,vk in (("后端声明","file"),("网络观察","observation")):
            prev=next(x for x in old.values() if x["kind"]==kind);next_=new[prev["id"]]
            self.assertEqual(next_["version_kind"],vk)
            self.assertNotEqual(prev["version"],next_["version"])

    def test_inherited_contract_parameters_respect_overrides_and_unresolved_references(self):
        path = "/items"
        inherited = dict(name="region", **{"in": "query"}, required=True)
        for params, expected, complete in (([dict(inherited, required=False)], [], True),
                                           ([{"$ref":"#/components/parameters/override"}], ["region"], False)):
            op = {"parameters":params, "responses":{"200":{}}}
            text = json.dumps({"openapi":"3.0.3","paths":{path:{"parameters":[inherited],"get":op}}})
            operations = operations_from_json(text,"contract.json")
            self.assertEqual(operations[0]["required_query"],expected)
            self.assertEqual(operations[0]["query_contract_complete"], complete)
            _,_,issues,_=assess([source(1,"",backend_routes=[route()],contracts=operations)],
                                {"network":[net(query_keys=[],query_keys_complete=True)]})
            self.assertFalse(any(i["category"]=="contradiction" for i in issues))

    def test_external_http_and_malformed_page_signatures_are_not_local_anchors(self):
        d,fs,_,_=assess([],
            {"network":[net(same_origin=False)],"ax":[dict(signature="https://other.example/path?private=value")]})
        self.assertFalse(d["fact_ids"])
        self.assertNotIn("private",str(fs))

    def test_composite_claims_do_not_fuse_response_fields_or_infer_click_causality(self):
        observations=[dict(method="GET", path="/items", kind=k, **v) for k,v in (
            ("runtime_response_fields", dict(fields=["a","b"])),
            ("runtime_response_fields", dict(fields=["a"])),
            ("runtime_status", dict(statuses=[200,201])),
            ("runtime_status", dict(statuses=[200,418])),
            ("runtime_action_context", dict(actions=["Open"])),
        )]
        runtime={"network":[net(request_id="first",action_label="Open",response_keys=["a"]),
                            net(request_id="second",action_label="Open",status=201,response_keys=["b"])]}
        d,_,_,_=assess([],runtime,candidate=claim(observations=observations))
        assessments=d["evidence_assessment"]["observations"]
        self.assertEqual([x["status"] for x in assessments],
                         ["not_independently_matched","observed_key_names","observed_http_status",
                          "not_independently_matched","temporal_context_only"])
        self.assertFalse(assessments[0]["fact_ids"])
        self.assertFalse(assessments[-1]["fact_ids"])

    def test_ambiguous_external_route_binding_does_not_erase_precise_source_line(self):
        rule=dict(kind="guard",condition="limit < 0",http_status=422,line_number=9,outcome_line=10)
        g=source(1,"v1",backend_routes=[route(conditions=[rule])],contracts=[spec(response="200")])
        candidate=claim(rule=rule,evidences=[dict(source_id=1,file_path="app.py",line_number=9)])
        report={"endpoints":[dict(method="GET",path="/items",path_ambiguous=True)]}
        d,fs,issues,_=assess([g],candidate=candidate,report=report)
        self.assertEqual({fs[i]["kind"] for i in d["direct_fact_ids"]},{"源码分支"})
        self.assertEqual(d["evidence_assessment"]["route_binding"],"ambiguous")
        self.assertEqual(d["review_state"],"unknown")
        self.assertFalse(any(i["category"]=="contradiction" for i in issues))
