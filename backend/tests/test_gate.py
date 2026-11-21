"""CI/CD gate_check 管理命令测试。"""
from __future__ import annotations

from io import StringIO

from django.core.management import CommandError, call_command
from django.test import TestCase

from apps.projects.management.commands.gate_check import run_gate_checks


class GateCheckTest(TestCase):
    def test_gate_check_passes_on_clean_project(self):
        res = run_gate_checks(strict_secrets=False)
        self.assertTrue(res["passed"])
        names = [c["name"] for c in res["checks"]]
        self.assertIn("django_check", names)
        self.assertIn("migrations_check", names)
        self.assertIn("secrets_check", names)

        out = StringIO()
        call_command("gate_check", stdout=out)
        self.assertIn("GATE CHECK PASSED", out.getvalue())

    def test_gate_check_strict_secrets_fails_on_weak_key(self):
        with self.settings(SECRET_KEY="short"):
            with self.assertRaises(CommandError):
                call_command("gate_check", "--strict-secrets", stdout=StringIO())
