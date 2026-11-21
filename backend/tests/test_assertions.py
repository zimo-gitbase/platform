"""自动数据断言：schema 推导、写入版本、只读执行与建单。"""
import json
import os
import sqlite3
import tempfile

from django.test import TestCase as DjangoTestCase, Client, override_settings
from django.contrib.auth import get_user_model

from apps.projects.models import Project, ProjectKnowledge
from apps.projects.assertions import (
    table_candidates,
    generate,
    generate_assertions,
    apply_to_case,
    detect_db_dialect,
    quote_identifier,
    fetch_real_constraints,
    generate_fk_invariants,
)
from apps.testcases.models import TestCase as CaseModel, TestCaseVersion
from apps.executions.dbcheck import run_checks
from apps.defects.models import Defect

TABLES = [
    {"name": "users", "columns": [{"name": "id", "type": "integer"},
                                  {"name": "email", "type": "text"}]},
    {"name": "orders", "columns": [{"name": "id", "type": "integer"},
                                   {"name": "user_id", "type": "integer"},
                                   {"name": "amount", "type": "numeric"},
                                   {"name": "status", "type": "text"}]},
]


class AssertionGenTest(DjangoTestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("as", password="x")
        self.project = Project.objects.create(name="断言项目", key="ASG", owner=self.user)
        self.case = CaseModel.objects.create(project=self.project, code="TC-AS1", title="下单成功",
                                            kind="api", current_version=1, status="active",
                                            tags=["platform:api"])
        TestCaseVersion.objects.create(testcase=self.case, version_no=1, steps=[],
                                       test_data={"data_checks": []})
        ProjectKnowledge.objects.create(project=self.project, sections={"data_model": TABLES})

    def test_schema_candidates_are_readonly_and_complete(self):
        rows = table_candidates(TABLES)
        titles = " ".join(r["title"] for r in rows)
        self.assertIn("users.id 不允许为空", titles)
        self.assertIn("users.id 不允许重复", titles)
        self.assertIn("orders.user_id 必须指向存在的 users", titles)
        self.assertIn("orders.amount 不应为负", titles)
        for r in rows:
            self.assertTrue(r["sql"].lower().startswith("select"))
            self.assertEqual(r["expect"], "empty")
            from apps.executions.dbcheck import validate_sql
            validate_sql(r["sql"])

    def test_llm_candidates_validate_and_reject_bad_sql(self):
        from unittest.mock import patch
        from apps.projects.assertions import llm_candidates
        fake = [
            {"title": "金额非负", "table": "orders",
             "sql": "SELECT * FROM orders WHERE amount < 0 LIMIT 5", "confidence": 0.8},
            {"title": "不存在的表", "table": "nope",
             "sql": "SELECT * FROM nope WHERE id IS NULL", "confidence": 0.9},
            {"title": "写操作", "table": "orders",
             "sql": "DELETE FROM orders", "confidence": 0.9},
        ]
        with patch("apps.core.llm.configured", return_value=True), \
                patch("apps.core.llm.chat_json", return_value=fake):
            rows, msg = llm_candidates(self.project, "下单金额不能为负", TABLES)
        kinds = [r["kind"] for r in rows]
        self.assertEqual(kinds.count("db"), 1)
        self.assertEqual(kinds.count("rejected"), 2)
        self.assertIn("AI 生成", msg)

    def test_generate_without_llm(self):
        out = generate(self.project, case=self.case, use_llm=False)
        self.assertGreater(len(out["candidates"]), 4)
        self.assertEqual(out["summary"]["tables"], 2)
        self.assertTrue(all(c["kind"] == "db" for c in out["candidates"]))

    def test_apply_creates_version_and_dedupes(self):
        out = generate(self.project, case=self.case, use_llm=False)
        picked = out["candidates"][:3]
        res = apply_to_case(self.case, picked, user=self.user)
        self.assertEqual(len(res["added"]), 3)
        self.case.refresh_from_db()
        self.assertEqual(self.case.current_version, 2)
        v = self.case.versions.get(version_no=2)
        checks = v.test_data["data_checks"]
        self.assertEqual(len(checks), 3)
        self.assertTrue(all(c["sql"] for c in checks))
        again = apply_to_case(self.case, picked, user=self.user)
        self.assertEqual(again["added"], [])
        self.assertEqual(len(again["skipped"]), 3)
        self.case.refresh_from_db()
        self.assertEqual(self.case.current_version, 2)

    def test_dbcheck_expect_empty(self):
        checks = [{"table": "t", "assert": "id 非空",
                   "sql": "SELECT * FROM t WHERE id IS NULL", "expect": "empty"}]
        with tempfile.TemporaryDirectory() as tmp:
            db = os.path.join(tmp, "x.db")
            con = sqlite3.connect(db)
            con.execute("create table t(id integer)")
            con.execute("insert into t values (1)")
            con.commit(); con.close()
            old = self.project.db_url
            self.project.db_url = db
            self.project.save(update_fields=["db_url"])
            res = run_checks(self.project, checks)
            self.assertTrue(res[0]["passed"])
            con = sqlite3.connect(db)
            con.execute("insert into t values (NULL)")
            con.commit(); con.close()
            res = run_checks(self.project, checks)
            self.assertFalse(res[0]["passed"])
            self.project.db_url = old
            self.project.save(update_fields=["db_url"])

    @override_settings(PLATFORM_AUTH_REQUIRED=False)
    def test_run_without_dsn_returns_409_not_failure(self):
        out = generate(self.project, case=self.case, use_llm=False)
        apply_to_case(self.case, out["candidates"][:2], user=self.user)
        r = Client().post(f"/api/testcases/{self.case.id}/assertions/run",
                          data="{}", content_type="application/json")
        self.assertEqual(r.status_code, 409)
        self.assertIn("未配置被测数据库", r.json()["error"])
        self.assertFalse(Defect.objects.filter(project=self.project).exists())

    @override_settings(PLATFORM_AUTH_REQUIRED=False)
    def test_api_generate_apply_run_and_defect(self):
        c = Client()
        r = c.post(f"/api/projects/{self.project.id}/assertions/generate",
                   data=json.dumps({"case_id": self.case.id, "use_llm": False}),
                   content_type="application/json")
        self.assertEqual(r.status_code, 200, r.content)
        cands = r.json()["candidates"]
        self.assertTrue(cands)
        picked = [cand for cand in cands if cand.get("column") == "amount"][:2]
        r = c.post(f"/api/testcases/{self.case.id}/assertions/apply",
                   data=json.dumps({"assertions": picked}), content_type="application/json")
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(len(r.json()["added"]), len(picked))
        # 造一个违规库：amount 为负
        with tempfile.TemporaryDirectory() as tmp:
            db = os.path.join(tmp, "biz.db")
            con = sqlite3.connect(db)
            con.execute("create table users(id integer, email text)")
            con.execute("insert into users values (1,'a@b.c')")
            con.execute("create table orders(id integer, user_id integer, amount numeric, status text)")
            con.execute("insert into orders values (1,1,-5,'paid')")
            con.commit(); con.close()
            self.project.db_url = db
            self.project.save(update_fields=["db_url"])
            r = c.post(f"/api/testcases/{self.case.id}/assertions/run",
                       data="{}", content_type="application/json")
            self.assertEqual(r.status_code, 200, r.content)
            body = r.json()
            self.assertEqual(body["status"], "failed")
            self.assertGreaterEqual(body["failed"], 1)
            self.assertTrue(Defect.objects.filter(project=self.project).exists())

    def test_detect_db_dialect_and_quote_identifier(self):
        self.assertEqual(detect_db_dialect("postgresql://user:pass@localhost:5432/db"), "postgresql")
        self.assertEqual(detect_db_dialect("postgres://localhost/db"), "postgresql")
        self.assertEqual(detect_db_dialect("mysql://user:pass@localhost:3306/db"), "mysql")
        self.assertEqual(detect_db_dialect("mysql+pymysql://localhost/db"), "mysql")
        self.assertEqual(detect_db_dialect("sqlite:///tmp/a.db"), "sqlite")
        self.assertEqual(detect_db_dialect(""), "sqlite")
        self.assertEqual(quote_identifier("users", "mysql"), "`users`")
        self.assertEqual(quote_identifier("users", "postgresql"), '"users"')

    def test_fetch_real_constraints_and_fk_invariants_sqlite(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = os.path.join(tmp, "meta.db")
            con = sqlite3.connect(db)
            con.execute("PRAGMA foreign_keys = ON")
            con.execute(
                "CREATE TABLE users ("
                "id INTEGER PRIMARY KEY, "
                "email TEXT NOT NULL UNIQUE, "
                "nickname TEXT"
                ")"
            )
            con.execute(
                "CREATE TABLE orders ("
                "id INTEGER PRIMARY KEY, "
                "user_id INTEGER NOT NULL REFERENCES users(id), "
                "amount NUMERIC"
                ")"
            )
            con.commit()
            con.close()

            dsn = f"sqlite:///{db}"
            constraints = fetch_real_constraints(dsn, "users")
            self.assertIn("id", constraints["pk_cols"])
            self.assertIn("email", constraints["notnull_cols"])
            self.assertIn("email", constraints["unique_cols"])

            fks = generate_fk_invariants(dsn, "orders")
            self.assertEqual(len(fks), 1)
            self.assertIn("SELECT COUNT(*) FROM orders", fks[0])
            self.assertIn("NOT IN (SELECT id FROM users)", fks[0])

            out = generate_assertions(self.project, case=self.case, use_llm=False, dsn=dsn)
            self.assertGreaterEqual(out["summary"]["real_constraint_count"], 2)
            self.assertGreaterEqual(out["summary"]["fk_invariant_count"], 1)


def test_jsonable_decimal_and_datetime():
    from decimal import Decimal
    from datetime import datetime
    from apps.executions.dbcheck import jsonable
    assert jsonable(Decimal("1.50")) == 1.5
    assert jsonable(datetime(2026, 11, 21, 10, 0)) == "2026-11-21T10:00:00"
    assert jsonable(b"\x01\x02") == "0102"
