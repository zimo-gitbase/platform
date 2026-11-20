"""阶段 1：技术栈画像与能力矩阵。"""
import json
import os
import tempfile

from django.test import TestCase, Client, override_settings
from django.contrib.auth import get_user_model

from apps.projects import stack, capabilities, knowledge
from apps.projects.models import Project


class StackProfileTest(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("stk", password="x")
        self.project = Project.objects.create(name="栈项目", key="STK", owner=self.user)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = self.tmp.name
        os.makedirs(os.path.join(root, "deploy"))
        open(os.path.join(root, "package.json"), "w").write(json.dumps({
            "dependencies": {"express": "^4", "kafkajs": "^2", "ioredis": "^5",
                             "bullmq": "^4", "react": "^18", "electron": "^30"},
            "devDependencies": {"jest": "^29"},
        }))
        open(os.path.join(root, "requirements.txt"), "w").write("fastapi\ncelery\npsycopg2-binary\n")
        open(os.path.join(root, "docker-compose.yml"), "w").write(
            "services:\n  db:\n    image: postgres:16\n  cache:\n    image: redis:7\n"
            "  mq:\n    image: rabbitmq:3\n")
        open(os.path.join(root, "AndroidManifest.xml"), "w").write("<manifest/>")
        open(os.path.join(root, "Podfile"), "w").write("platform :ios\n")
        open(os.path.join(root, "schema.sql"), "w").write(
            "create table users (id uuid primary key, created_at timestamptz);\n")
        open(os.path.join(root, "deploy", "cron.yaml"), "w").write("kind: CronJob\n")
        self.root = root

    def test_detects_stack_and_platforms(self):
        profile = stack.build_stack(self.root)
        self.assertIn("desktop", profile["platforms"])
        self.assertIn("web", profile["platforms"])
        self.assertIn("android", profile["platforms"])
        self.assertIn("ios", profile["platforms"])
        self.assertIn("Express", profile["frameworks"])
        self.assertIn("FastAPI", profile["frameworks"])
        dbs = {i["tech"] for i in profile["capabilities"]["database"]}
        self.assertIn("postgresql", dbs)
        self.assertEqual(len(profile["platforms"]), len(set(profile["platforms"])))
        queues = {i["tech"] for i in profile["capabilities"]["queue"]}
        self.assertTrue({"kafka", "rabbitmq", "redis", "bullmq"} <= queues)
        sched = {i["tech"] for i in profile["capabilities"]["scheduler"]}
        self.assertTrue({"celery", "bullmq_repeat", "kubernetes_cronjob"} <= sched)
        self.assertTrue(any(e["file"] == "package.json" for e in profile["evidence"]))

    def test_capability_gaps_are_explicit(self):
        profile = stack.build_stack(self.root)
        matrix = capabilities.evaluate(profile)
        gap_techs = {g["tech"] for g in matrix["gaps"]}
        self.assertIn("desktop", gap_techs)
        self.assertIn("android", gap_techs)
        supported = {s["tech"] for s in matrix["supported"]}
        self.assertIn("postgresql", supported)
        self.assertIn("redis", supported)
        self.assertIn("kafka", supported)

    def test_knowledge_and_api(self):
        snap = knowledge.build(self.project, code_path=self.root)
        self.assertIn("stack_profile", snap.sections)
        self.assertEqual(snap.stats["platforms"], 4)
        self.assertGreater(snap.stats["stack_gaps"], 0)
        client = Client()
        with self.settings(PLATFORM_AUTH_REQUIRED=False):
            r = client.get(f"/api/projects/{self.project.id}/stack-profile")
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.json()["matrix"]["gaps"])
