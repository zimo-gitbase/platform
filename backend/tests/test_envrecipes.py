"""系统域 S1（临时环境配方）验收：compose 校验与服务解析、无 Docker 时明确
回报 unavailable（不假装启动）、非法 compose 被拒。真实 docker 拉起需在装有
Docker 的机器（Mac）上验证，VM 无 Docker 环境。
"""
import json
from unittest import mock
from django.test import TestCase as DjangoTestCase, Client

COMPOSE = """services:
  web:
    image: nginx:alpine
    ports: ["18080:80"]
  db:
    image: postgres:16-alpine
"""


class EnvRecipeTest(DjangoTestCase):
    def setUp(self):
        self.client = Client()
        resp = self.client.post("/api/projects/", data=json.dumps({"name": "配方", "key": "ENV"}),
                                content_type="application/json")
        self.project_id = resp.json()["id"]

    def post(self, url, payload):
        return self.client.post(url, data=json.dumps(payload), content_type="application/json")

    def test_create_parses_services(self):
        body = self.post(f"/api/projects/{self.project_id}/env-recipes",
                         {"name": "冒烟环境", "compose_yaml": COMPOSE}).json()
        self.assertEqual(body["services"], ["db", "web"])
        self.assertEqual(body["status"], "idle")
        # 平台统一约定：视图层 ValueError 由错误中间件转 JSON 错误响应（前端展示 error 文案）
        bad = self.post(f"/api/projects/{self.project_id}/env-recipes",
                        {"name": "坏配方", "compose_yaml": "foo: [unclosed"})
        self.assertIn("compose", bad.json()["error"])
        empty = self.post(f"/api/projects/{self.project_id}/env-recipes",
                          {"name": "空配方", "compose_yaml": "version: '3'"})
        self.assertIn("services", empty.json()["error"])

    def test_up_without_docker_is_unavailable(self):
        body = self.post(f"/api/projects/{self.project_id}/env-recipes",
                         {"name": "冒烟环境", "compose_yaml": COMPOSE}).json()
        with mock.patch("apps.projects.envrecipes.shutil.which", return_value=None):
            resp = self.post(f"/api/env-recipes/{body['id']}/up", {})
        self.assertEqual(resp.json()["status"], "unavailable")
        self.assertIn("docker", resp.json()["last_note"].lower())
