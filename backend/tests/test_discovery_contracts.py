import json
from pathlib import Path
from tempfile import TemporaryDirectory

from django.test import SimpleTestCase

from apps.requirements_mgmt.discovery.contracts import ContractIndex, path_matches
from apps.requirements_mgmt.discovery.sources import Root, SourceIndex
from apps.requirements_mgmt.discovery.trace import link_actions

SPEC = """openapi: 3.0.3
servers:
  - url: /service
paths:
  /items/{code}:
    get:
      parameters:
        - in: query
          name: start
          required: true
          schema: {type: integer, minimum: 0}
      responses:
        200:
          content:
            application/json:
              schema: {$ref: '#/components/schemas/Item'}
    post:
      responses:
        201: {description: created}
components:
  schemas:
    Item:
      type: object
      required: [name]
      properties:
        name: {type: string, maxLength: 42}
        password: {type: string}
"""


class ContractTests(SimpleTestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)
        (self.path / "openapi.yml").write_text(SPEC)
        self.index = lambda: SourceIndex([Root(2, "backend", self.path)])
        self.request = {"basis": "trusted_event_initiator", "request_id": "101", "method": "GET",
                        "path": "/service/items/17", "outcome": "received", "status": 200,
                        "query_keys": ["start"], "query_keys_complete": True,
                        "response_kind": "object", "response_keys": ["name"], "response_keys_complete": True}

    def check(self, **fields):
        return ContractIndex(self.index()).check({**self.request, **fields})

    def test_qualified_path_and_method_and_exact_schema_location(self):
        data = self.check()
        self.assertEqual(data["status"], "candidate")
        self.assertFalse(data["conflicts"])
        op = data["operation"]
        self.assertEqual(op["parameters"][0]["constraints"]["minimum"], "0")
        field, = op["responses"]["200"]["fields"]
        self.assertEqual((field["name"],field["constraints"],field["required"]), ("name", {"maxLength":"42"},True))
        self.assertEqual(SPEC.splitlines()[field["source"]["line"]-1].strip(), "name: {type: string, maxLength: 42}")
        self.assertEqual(self.check(method="POST",status=201)["operation"]["method"],"POST")
        self.assertNotIn("password", json.dumps(data))
        for method, route in [("GET","/other/items/17"),("GET","/service/items/17/"),("PATCH","/service/items/17")]:
            self.assertEqual(self.check(method=method,path=route)["status"],"unmatched")

    def test_conflicts_require_complete_observations(self):
        missing = self.check(query_keys=[], response_keys=[])
        self.assertEqual(missing["status"],"conflict")
        self.assertEqual({c["reason"] for c in missing["conflicts"]}, {"missing_query_field","missing_response_field"})
        redacted = self.check(query_keys=[], response_keys=[], query_keys_complete=False, response_keys_complete=False)
        self.assertEqual(set(redacted["gaps"]),{"query_shape_incomplete","response_shape_incomplete"})
        self.assertEqual(redacted["conflicts"], [])
        self.assertEqual(self.check(status=403)["conflicts"][0]["reason"],"undeclared_status")
        self.assertEqual(self.check(status=403,outcome="failed_or_blocked")["conflicts"],[])
        self.assertEqual(self.check(response_kind="array")["conflicts"][0]["reason"],"response_type_mismatch")

    def test_duplicate_spec_does_not_pick_one_or_assign_technical_operations(self):
        (self.path / "copy").mkdir()
        (self.path / "copy/openapi.yaml").write_text(SPEC)
        self.assertEqual(self.check()["status"],"ambiguous")
        trace = link_actions(self.index(), {"revision":2, "interaction_trace":{"capture":"chromium",
            "actions":[{"sequence":1, "requests":[self.request], "handlers":[]}]}})
        self.assertEqual(len(trace["unlinked_operations"]),4)

    def test_offline_references_only_and_hostile_contracts_do_not_abort_other_sources(self):
        (self.path / "swagger.yml").write_text("key: &a [*a]")
        (self.path / "openapi.yml").write_text(SPEC.replace("#/components/schemas/Item","http://local.invalid/file"))
        contracts = ContractIndex(self.index())
        self.assertEqual({g["reason"] for g in contracts.gaps}, {"invalid_contract","unresolved_contract_reference"})
        self.assertEqual(contracts.check(self.request)["status"],"candidate")
        self.assertNotIn("local.invalid",str(contracts.operations))

    def test_document_reference_never_creates_schema(self):
        (self.path / "API.md").write_text("## Data\n```\nGET /other/{id}/\n```\nGET /other/?value=hidden")
        data = self.check(path="/other/3/")
        self.assertEqual(data["status"],"unmatched")
        self.assertEqual(data["references"][0]["source"]["line"],3)
        self.assertNotIn("hidden", str(data))

    def test_literal_paths_take_precedence_and_converter_types_are_respected(self):
        (self.path / "swagger.json").write_text(json.dumps({
            "swagger":"2.0", "paths":{"/service/items/17":{"get":{"responses":{"default":{}}}}}}))
        self.assertEqual(self.check()["operation"]["template"],"/service/items/17")
        self.assertTrue(path_matches("/a/<int:id>","/a/1"))
        for path in ["/a/abc", "/a/1%2f2", "/a/1/", "/a/[redacted]"]:
            self.assertFalse(path_matches("/a/<int:id>",path))
        self.assertFalse(path_matches("/a/<unsupported:id>","/a/1"))
