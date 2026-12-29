"""Native parser availability must not break Django migration or unrelated APIs."""
import os
import subprocess
import sys
from tempfile import TemporaryDirectory
from pathlib import Path

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase
from unittest.mock import patch

from apps.projects.models import Project
from apps.requirements_mgmt.discovery.views import discovery_command


class StartupDependencyIsolationTests(SimpleTestCase):
    def test_django_check_succeeds_without_javascript_grammar(self):
        # A separate interpreter is essential: other test modules may already
        # have imported the grammar and URL config in this process.
        script = """
import importlib.abc, os, sys
class MissingGrammar(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if fullname == "tree_sitter_javascript":
            raise ModuleNotFoundError("No module named 'tree_sitter_javascript'", name=fullname)
sys.meta_path.insert(0, MissingGrammar())
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
from django.core.management import execute_from_command_line
execute_from_command_line(["manage.py", "check"])
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.core.management import call_command
from django.test import Client
# Build the previous main-branch schema and data, then upgrade in place.
executor = MigrationExecutor(connection)
previous = {"projects":"0023_alter_discoveredapi_source",
            "requirements_mgmt":"0007_reverse_job",
            "testcases":"0010_testcase_module",
            "defects":"0005_defect_module"}
targets = [(app, previous.get(app, name)) for app, name in executor.loader.graph.leaf_nodes()]
executor.migrate(targets)
old = executor.loader.project_state(targets).apps
user, _ = old.get_model("auth","User").objects.get_or_create(username="steven")
p = old.get_model("projects","Project").objects.create(name="Existing project",key="OLDSTART",owner_id=user.pk)
old.get_model("requirements_mgmt","Requirement").objects.create(project_id=p.pk,code="REQ-1",title="Existing requirement",module="Checkout")
old.get_model("testcases","TestCase").objects.create(project_id=p.pk,code="TC-1",title="Existing case",kind="ui",module="Checkout")
old.get_model("defects","Defect").objects.create(project_id=p.pk,code="BUG-1",title="Existing defect",module="Checkout")
call_command("migrate", interactive=False, verbosity=0)
client = Client()
paths = ["/api/projects/", f"/api/projects/{p.pk}/requirements/", f"/api/projects/{p.pk}/testcases/",
         f"/api/projects/{p.pk}/defects/", f"/api/projects/{p.pk}/product-modules",
         f"/api/projects/{p.pk}/requirements/reverse-jobs"]
for path in paths:
    result = client.get(path)
    assert result.status_code == 200, (path,result.status_code,result.content[:400])
from apps.requirements_mgmt.models import Requirement
from apps.testcases.models import TestCase
from apps.defects.models import Defect
for model in (Requirement,TestCase,Defect):
    assert model.objects.filter(project_id=p.pk,module="Checkout",module_node__isnull=True).count()==1
assert "tree_sitter_javascript" not in sys.modules
"""
        env = {**os.environ, "PLATFORM_SKIP_DOTENV": "1", "PLATFORM_AUTOFIX": "0",
               "DB_ENGINE": "sqlite", "SQLITE_PATH": ":memory:", "PLATFORM_AUTH_REQUIRED":"0", "DJANGO_DEBUG":"false"}
        result = subprocess.run([sys.executable, "-c", script], cwd=Path(__file__).resolve().parents[1],
                                env=env, capture_output=True, text=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr[-3000:])


    def test_start_script_uses_existing_venv_python_for_install_and_server(self):
        script = Path(__file__).resolve().parents[2] / "start-dev.sh"
        with TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "start-dev.sh").write_bytes(script.read_bytes())
            binary = root / "backend" / ".venv" / "bin" / "python"
            binary.parent.mkdir(parents=True)
            binary.write_text("""#!/bin/sh
printf '%s\n' "$*" >> "$TEST_LOG"
case "$*" in
  '-m pip --version') [ -f "$TEST_LOG.pip" ]; exit $? ;;
  '-m ensurepip --upgrade') touch "$TEST_LOG.pip" ;;
esac
exit 0
""")
            binary.chmod(0o755)
            log = root / "commands.txt"
            result = subprocess.run(["sh", str(root / "start-dev.sh")], cwd=root,
                                    env={**os.environ,"TEST_LOG":str(log),"BACKEND_PORT":"8765"},
                                    capture_output=True,text=True,timeout=15)
            self.assertEqual(result.returncode,0,result.stderr)
            calls=log.read_text().splitlines()
            self.assertIn("-m ensurepip --upgrade",calls)
            self.assertIn("-m pip install -q -r requirements.txt",calls)
            self.assertIn("manage.py migrate --noinput",calls)
            self.assertIn("manage.py runserver 127.0.0.1:8765",calls)
            self.assertEqual((root/".backend-port").read_text().strip(),"8765")


class MissingParserFeatureTests(TestCase):
    def test_trace_fails_closed_with_dependency_error_but_project_list_works(self):
        owner = get_user_model().objects.create(username="parser-owner")
        project = Project.objects.create(name="Parser isolation", key="PARSE", owner=owner)
        # Simulate a native analyzer import error even if other tests loaded it.
        import builtins
        original = builtins.__import__
        def missing(name, globals=None, locals=None, fromlist=(), level=0):
            if level == 1 and name == "trace" and "link_actions" in fromlist:
                raise ModuleNotFoundError("No module named 'tree_sitter_javascript'", name="tree_sitter_javascript")
            return original(name, globals, locals, fromlist, level)
        with patch("builtins.__import__", side_effect=missing):
            with self.settings(PLATFORM_AUTH_REQUIRED=False):
                response = self.client.get("/api/projects/")
                self.assertEqual(response.status_code, 200)
            sources, status = discovery_command(project.pk, owner.pk, "sources", {})
            self.assertEqual(status, 200)
            self.assertTrue(sources["ok"])
            for cmd in ("trace", "atomic-preview", "atomic-save"):
                with self.assertLogs("apps.requirements_mgmt.discovery.views", level="ERROR"):
                    data, status = discovery_command(project.pk, owner.pk, cmd, {})
                self.assertEqual(status, 503)
                self.assertEqual(data["code"], "discovery_dependencies_unavailable")
                self.assertEqual(data["assertion_result"], "not_checked")
                self.assertIn("start-dev.sh", data["error"])
