"""Operation identity is method + path; source agreement is not a business acceptance test."""
from django.test import SimpleTestCase

from apps.requirements_mgmt.cross_verify import build_cross_verification, normalize_endpoint_path


class OperationAlignmentTests(SimpleTestCase):
    path = "/api/records"

    def op(self, method=None, path=None, **data):
        return {"path": path or self.path, **({"method": method} if method is not None else {}), **data}

    def run_report(self, *, be=(), fe=(), rt=(), contracts=(), probes=()):
        report = build_cross_verification(
            [{"backend_routes": be, "frontend_calls": fe, "contracts": contracts}],
            {"network": rt, "probes": probes},
        )
        rows = {(e["method"], e["path"]): e for e in report["endpoints"]}
        self.assertEqual(len(rows), len(report["endpoints"]))
        self.assertEqual(report["summary"]["verified_total"], sum(
            e["status"].startswith("verified_") for e in rows.values()))
        return report, rows

    def test_partial_handler_does_not_invalidate_observed_or_neighbour_operation(self):
        post = self.op("POST", method_scope_complete=False, body_keys=["text"], status_codes=[201])
        get = self.op("GET", status=200, query_keys=["page"])
        report, rows = self.run_report(be=[post], rt=[get])
        self.assertFalse(report["mismatches"])
        self.assertEqual(report["summary"]["verified_total"], 0)
        self.assertEqual(rows["GET", self.path]["status"], "runtime_only")
        self.assertEqual(rows["POST", self.path]["status"], "backend_only")
        self.assertEqual(rows["GET", self.path]["body_keys"], [])
        self.assertEqual(rows["POST", self.path]["query_keys"], [])
        self.assertEqual(rows["POST", self.path]["rt_statuses"], [])
        self.assertEqual(rows["GET", self.path]["be_methods"], [])

    def test_exact_sibling_with_error_cannot_taint_success(self):
        ops = [self.op("GET"), self.op("POST")]
        _, rows = self.run_report(be=ops, fe=ops, rt=[
            self.op("GET", status=200, response_keys=["list"]), self.op("POST", status=503)])
        self.assertEqual(rows["GET", self.path]["status"], "verified_triple")
        self.assertEqual(rows["GET", self.path]["rt_response_keys"], ["list"])
        self.assertEqual(rows["POST", self.path]["status"], "conflict")

    def test_wrong_method_is_located_at_issued_operation(self):
        get = self.op("GET", method_scope_complete=True)
        report, rows = self.run_report(be=[get], fe=[get], rt=[self.op("PUT", status=200)])
        self.assertEqual(rows["PUT", self.path]["status"], "conflict")
        self.assertEqual(rows["GET", self.path]["rt_statuses"], [])
        self.assertEqual([(m["method"], m["kind"]) for m in report["mismatches"]],
                         [("PUT", "runtime_method_mismatch")])

    def test_a_call_site_list_is_not_a_closed_backend_contract(self):
        report, rows = self.run_report(fe=[self.op("POST")], rt=[self.op("GET", status=200)])
        self.assertFalse(report["mismatches"])
        self.assertEqual(rows["POST", self.path]["status"], "frontend_only")
        self.assertEqual(rows["GET", self.path]["status"], "runtime_only")

    def test_unknown_method_does_not_become_get_or_corroborate_other_evidence(self):
        report, rows = self.run_report(be=[self.op("GET"), self.op("ANY")], fe=[self.op()],
            rt=[self.op(status=200), self.op("DELETE", status=200)])
        self.assertFalse(report["mismatches"])
        self.assertEqual(report["summary"]["verified_total"], 0)
        self.assertEqual(rows["GET", self.path]["rt_statuses"], [])
        self.assertEqual(rows["ANY", self.path]["status"], "incomplete")

    def test_heads_and_preflights_do_not_lend_a_get_response_or_auth_probe(self):
        report, rows = self.run_report(be=[self.op("GET")], rt=[
            self.op("HEAD", status=200), self.op("OPTIONS", status=204)],
            probes=[self.op("POST", auth_required=True)])
        self.assertFalse(report["mismatches"])
        self.assertEqual(report["summary"]["verified_total"], 0)
        self.assertFalse(rows["GET", self.path]["has_auth"])

    def test_static_parameter_reads_are_not_closed_schemas(self):
        report, rows = self.run_report(be=[self.op("POST", body_keys=["name"], query_keys=["size"])],
            rt=[self.op("POST", status=201, query_keys=["size", "after"], body_keys=["name", "color"])])
        self.assertFalse(report["mismatches"])
        post = rows["POST", self.path]
        self.assertEqual(post["status"], "incomplete")
        self.assertIn("请求体", " ".join(post["issues"]))
        self.assertIn("查询", " ".join(post["issues"]))

    def test_closed_contract_uses_individual_successful_samples_and_same_operation(self):
        ops = [self.op("GET"), self.op("POST")]
        spec = self.op("GET", required_query=["locale"], responses=["2XX"])
        post = self.op("POST", required_query=["cursor"], responses=["201"])
        report, rows = self.run_report(be=ops, rt=[
            self.op("GET", status=200, query_keys=["locale"], query_keys_complete=True),
            self.op("GET", status=201, query_keys=[], query_keys_complete=True),
            self.op("POST", status=201, query_keys=["cursor[redacted]"], query_keys_complete=True)], contracts=[spec, post])
        self.assertEqual([(d["method"], d["kind"]) for d in report["mismatches"]], [("GET", "required_query")])
        self.assertEqual(rows["POST", self.path]["status"], "verified_be_runtime")
        # A shorter/empty buffer does not prove absence either, unless the
        # collector explicitly attests completeness.
        partial, _ = self.run_report(be=ops, contracts=[spec], rt=[
            self.op("GET", status=200, query_keys=[])])
        self.assertFalse(partial["mismatches"])
        self.assertEqual(partial["endpoints"][0]["runtime_contract_findings"][0]["category"], "scenario_gap")
        # The collector keeps at most 20 names. A full buffer is not proof of absence.
        report, _ = self.run_report(be=ops, contracts=[spec], rt=[
            self.op("GET", status=200, query_keys=[str(x) for x in range(20)])])
        self.assertFalse(report["mismatches"])

    def test_declared_rejection_is_retained_but_not_a_success_or_false_conflict(self):
        op = self.op("POST", status_codes=[201, 422])
        contracts = [self.op("POST", responses=["201", "422"])]
        report, rows = self.run_report(be=[op], rt=[self.op("POST", status=422)], contracts=contracts)
        self.assertFalse(report["mismatches"])
        self.assertEqual(rows["POST", self.path]["status"], "incomplete")
        self.assertEqual(rows["POST", self.path]["rt_statuses"], [422])
        unexpected, _ = self.run_report(be=[op], rt=[self.op("POST", status=200)], contracts=contracts)
        self.assertEqual(unexpected["mismatches"][0]["kind"], "response_contract")

    def test_missing_interim_redirect_or_aborted_responses_cannot_be_counted(self):
        get = self.op("GET")
        for observation in (self.op("GET", status=None), self.op("GET", status=101),
                self.op("GET", status=True), self.op("GET", status=302),
                self.op("GET", status=None, error="net::ERR_ABORTED")):
            with self.subTest(observation=observation):
                report, rows = self.run_report(be=[get], fe=[get], rt=[self.op("GET", status=200), observation])
                self.assertEqual(report["summary"]["verified_total"], 0)
                self.assertEqual(rows["GET", self.path]["status"], "incomplete")

    def test_ambiguous_typed_redacted_or_literal_paths_never_count_as_agreement(self):
        uuid = "a1b2c3d4-1111-2222-3333-0123456789ab"
        for declaration, observation in (("<int:n>", uuid), ("<uuid:t>", "111"), ("100", "101"),
                                         ("<int:n>", "{id}")):
            with self.subTest(declaration=declaration, observation=observation):
                report, _ = self.run_report(be=[self.op("GET", "/r/" + declaration)],
                                             rt=[self.op("GET", "/r/" + observation, status=200)])
                self.assertEqual(report["summary"]["verified_total"], 0)
        report, _ = self.run_report(be=[self.op("GET", "/r/<int:n>")], rt=[self.op("GET", "/r/23", status=200)])
        self.assertEqual(report["summary"]["verified_be_runtime"], 1)
        report, _ = self.run_report(fe=[self.op("GET", "/r/100")], rt=[self.op("GET", "/r/101", status=200)])
        self.assertEqual(report["summary"]["verified_total"], 0)

    def test_case_suffix_and_catchalls_are_not_generic_dynamic_segments(self):
        for a,b in (("/r/X","/r/x"), ("/r/:id.json","/r/42"), ("/r/<path:p>","/r/{n}"),
                    ("/r/[...parts]","/r/[id]"), ("/r/a//b","/r/a/b")):
            with self.subTest(a=a,b=b):
                self.assertNotEqual(normalize_endpoint_path(a), normalize_endpoint_path(b))
                report, _ = self.run_report(be=[self.op("GET", a)], rt=[self.op("GET", b, status=200)])
                self.assertEqual(report["summary"]["verified_total"], 0)

    def test_call_chain_and_source_location_survive_matching(self):
        chain = [{"file_path": "client/api.ts", "line_number": 17, "snippet": "loadPage();"}]
        source = {"file_path": "components/List.vue", "line_number": 8}
        _, rows = self.run_report(fe=[self.op("GET", call_chain=chain, source_anchor=source)])
        cs, = rows["GET", self.path]["call_sites"]
        self.assertEqual(cs["call_chain"], chain)
        self.assertEqual(cs["source_anchor"], source)

    def test_incompatible_redacted_probe_does_not_supply_access_control(self):
        _, rows = self.run_report(be=[self.op("GET", "/r/100")],
            probes=[self.op("GET", "/r/101", auth_required=True)])
        self.assertFalse(rows["GET", "/r/{param}"]["has_auth"])

    def test_method_specific_deployment_contradictions_require_closed_sets(self):
        base = self.op("GET", platform="one", method_scope_complete=True)
        others = [self.op(m, platform="two", method_scope_complete=True) for m in ("GET", "POST")]
        report, rows = self.run_report(be=[base, *others])
        self.assertEqual([(m["method"], m["kind"]) for m in report["mismatches"]], [("POST", "multi_runtime_drift")])
        self.assertEqual(rows["GET", self.path]["status"], "backend_only")
        partial, _ = self.run_report(be=[{**base, "method_scope_complete": False}, *others])
        self.assertFalse(partial["mismatches"])

    def test_lexical_hint_must_preserve_the_raw_path_and_type_before_verifying(self):
        be = self.op("GET", "/r/<int:n>")
        fe = self.op("GET", "/r/${n}")
        accepted, _ = self.run_report(be=[be], fe=[fe], rt=[
            self.op("GET", "/r/{id}", path_template="/r/{int}", status=200)])
        self.assertEqual(accepted["summary"]["verified_triple"], 1)
        for path, hint in (("/r/{uuid}", "/r/{int}"), ("/r/{id}", "/other/{int}"),
                           ("/r/{id}/extra", "/r/{int}"), ("/r/{id}", "/r/{hex}")):
            with self.subTest(path=path, hint=hint):
                report, _ = self.run_report(be=[be], fe=[fe], rt=[self.op("GET", path, path_template=hint, status=200)])
                self.assertEqual(report["summary"]["verified_triple"], 0)

    def test_without_a_backend_incompatible_typed_caller_is_still_unresolved(self):
        _, rows = self.run_report(fe=[self.op("GET", "/r/<uuid:entry>")],
            rt=[self.op("GET", "/r/{id}", path_template="/r/{int}", status=200)])
        self.assertTrue(rows["GET", "/r/{param}"]["path_ambiguous"])
        self.assertEqual(rows["GET", "/r/{param}"]["status"], "incomplete")
