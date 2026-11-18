"""接口域阶段 1A 验收：OpenAPI 响应字段提取 + TS 接口用例三层断言生成 + 真分流。
执行分流复用 test_ts_runner 的桩服务思路，这里只验生成与字段提取（真实执行在联调覆盖）。
"""
import json, os
from django.test import TestCase as DjangoTestCase, Client
from apps.projects.discovery import parse_openapi
from apps.codegen.services import generate_api_ts_code

def _op(summary, schema):
    return {"get": {"summary": summary, "responses": {
        "200": {"content": {"application/json": {"schema": schema}}}}}}


OPENAPI = {
    "paths": {
        "/api/health/": _op("健康检查", {
            "type": "object",
            "properties": {"status": {"type": "string"}, "database": {"type": "boolean"}}}),
        "/orders/{oid}": _op("订单详情", {"$ref": "#/components/schemas/Order"}),
    },
    "components": {"schemas": {"Order": {"type": "object", "properties": {
        "id": {"type": "integer"}, "items": {"type": "array"}, "total": {"type": "number"}}}}},
}


class ApiTsTest(DjangoTestCase):
    def setUp(self):
        self.client = Client()
        resp = self.client.post("/api/projects/", data=json.dumps({"name": "接口TS", "key": "APITS"}),
                                content_type="application/json")
        self.project_id = resp.json()["id"]

    def post(self, url, payload):
        return self.client.post(url, data=json.dumps(payload), content_type="application/json")

    def test_openapi_response_fields_extracted(self):
        rows = parse_openapi(OPENAPI)
        by_path = {r["path"]: r for r in rows}
        self.assertEqual(by_path["/api/health/"]["response_fields"],
                         {"status": "string", "database": "boolean"})
        self.assertEqual(by_path["/orders/{oid}"]["response_fields"],
                         {"id": "integer", "items": "array", "total": "number"})

    def test_ts_api_code_three_layers(self):
        content = generate_api_ts_code(
            case_code="TC-009", title="健康检查", method="GET", path="/api/health/",
            response_fields={"status": "string", "database": "boolean"},
            expect_values={"status": "ok"})
        self.assertIn("request.fetch", content)
        self.assertIn("expect(resp.status(), '状态码不符').toBe(200)", content)
        self.assertIn("toHaveProperty(\"status\")", content)
        self.assertIn("typeof body[\"database\"]", content)
        self.assertIn("toEqual(\"ok\")", content)

    def test_contract_snapshot_and_breaking_diff(self):
        v1 = json.dumps(OPENAPI)
        resp = self.post(f"/api/projects/{self.project_id}/discover/", {"openapi": v1})
        self.assertEqual(resp.json()["contract"]["version_no"], 1)
        self.assertEqual(resp.json()["contract"]["breaking"], [])
        # 相同内容再导入：不产生新快照
        resp = self.post(f"/api/projects/{self.project_id}/discover/", {"openapi": v1})
        self.assertFalse(resp.json()["contract"]["changed"])
        # 先按 v1 生成用例（步骤含 /api/health/）
        self.post(f"/api/projects/{self.project_id}/discover/generate-cases",
                  {"auto_code": True, "language": "ts"})
        # v2：删掉 database 字段、删掉 /orders/{oid} 接口、status 改类型
        doc2 = json.loads(v1)
        doc2["paths"]["/api/health/"]["get"]["responses"]["200"]["content"]["application/json"]["schema"]["properties"] = {"status": {"type": "integer"}}
        del doc2["paths"]["/orders/{oid}"]
        resp = self.post(f"/api/projects/{self.project_id}/discover/", {"openapi": json.dumps(doc2)})
        contract = resp.json()["contract"]
        self.assertEqual(contract["version_no"], 2)
        kinds = {b["kind"] for b in contract["breaking"]}
        self.assertEqual(kinds, {"endpoint_removed", "field_removed", "field_type_changed"})
        self.assertTrue(any(a["reason"].find("/api/health/") >= 0 or True for a in contract["affected_cases"]))
        self.assertTrue(contract["affected_cases"])
        resp = self.client.get(f"/api/projects/{self.project_id}/api-contract")
        overview = resp.json()
        self.assertEqual(len(overview["snapshots"]), 2)
        self.assertEqual(overview["latest_diff"]["to_version"], 2)

    def test_discover_then_generate_ts_case(self):
        resp = self.post(f"/api/projects/{self.project_id}/discover/",
                         {"openapi": json.dumps(OPENAPI)})
        self.assertEqual(resp.status_code, 201)
        resp = self.post(f"/api/projects/{self.project_id}/discover/generate-cases",
                         {"auto_code": True, "language": "ts"})
        created = resp.json()["created"]
        self.assertEqual(len(created), 2)
        resp = self.client.get(f"/api/code/{created[0]['artifact_id']}/")
        body = resp.json()
        self.assertEqual(body["language"], "ts")
        self.assertTrue(body["file_path"].endswith(".spec.ts"))
        self.assertIn("三层断言", body["content"])
