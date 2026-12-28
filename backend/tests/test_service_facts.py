from pathlib import Path
from tempfile import TemporaryDirectory

from django.test import SimpleTestCase

from apps.requirements_mgmt.service_facts import enrich_service_routes


class ServiceFactsTests(SimpleTestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def write(self, name, value):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(value)

    def inspect(self, *methods, **limits):
        routes = [{"path": "/api/order", "method": m, "file_path": "backend/items/views.py",
                   "line_number": 2, "platform": "django", "handler": "handler"} for m in methods]
        files = [p.relative_to(self.root).as_posix() for p in self.root.rglob("*.py")]
        enriched = enrich_service_routes(self.root, routes, files, **limits)
        self.assertTrue(all("service_facts" not in route for route in routes))
        for row in enriched:
            for fact in row.get("service_facts", []):
                self.assertEqual(fact["execution_state"], "unknown")
                self.assertTrue((self.root / fact["file_path"]).is_file())
                self.assertGreater(fact["line_number"], 0)
        return enriched

    def test_method_specific_local_and_imported_service_with_guard_calculation_and_orm(self):
        self.write("backend/items/views.py", '''from . import services as svc
def handler(request):
    if request.method == "POST":
        return svc.insert(request.data)
    return svc.list_records()
''')
        self.write("backend/items/services.py", '''from .models import Record
def insert(data):
    from .adjust import total as calculate
    amount = calculate(data["quantity"])
    if amount <= 0:
        return {"state": "invalid"}
    Record.objects.create(amount=amount)
    return {"state": "accepted"}

def list_records():
    return {"state": "listed"}
''')
        self.write("backend/items/models.py", 'from django.db import models\nclass Record(models.Model): pass\n')
        self.write("backend/items/adjust.py", '''def total(quantity):
    return quantity * 2
''')
        post, get = self.inspect("POST", "GET")
        p = post["service_facts"]
        g = get["service_facts"]
        self.assertEqual({f["kind"] for f in p}, {"service_call", "service_return", "service_calculation", "service_persistence"})
        self.assertEqual({f["function"] for f in g}, {"handler", "list_records"})
        calc = next(f for f in p if f["kind"] == "service_calculation")
        self.assertEqual(calc["file_path"], "backend/items/adjust.py")
        self.assertEqual(calc["line_number"], 2)
        self.assertEqual(len(calc["call_chain"]), 2)
        self.assertEqual(calc["call_chain"][1]["caller"]["line_number"], 4)
        invalid = next(f for f in p if f["kind"] == "service_return" and "invalid" in f["detail"])
        self.assertEqual(invalid["condition"], "amount <= 0")
        write = next(f for f in p if f["kind"] == "service_persistence")
        self.assertEqual(write["condition"], "not (amount <= 0)")
        self.assertEqual(write["file_path"], "backend/items/services.py")

    def test_rebinding_and_ambiguous_absolute_import_fail_closed(self):
        self.write("backend/items/views.py", '''from catalog import execute
def handler(request):
    return execute()
''')
        self.write("a/catalog.py", "def execute(): return 1\n")
        self.write("b/catalog.py", "def execute(): return 2\n")
        row, = self.inspect("GET")
        self.assertFalse(row.get("service_facts"))
        self.assertTrue(row["service_gaps"])
        self.write("backend/items/views.py", '''def execute(): return 42
def handler(request):
    execute = request.callback
    return execute()
''')
        row, = self.inspect("GET")
        self.assertFalse(row.get("service_facts"))

    def test_depth_recursion_unreachable_and_unknown_method(self):
        self.write("backend/items/views.py", '''from .services import recursive
def handler(request):
    return recursive()
    never_reached()
''')
        self.write("backend/items/services.py", '''def recursive():
    return recursive()
def never_reached(): return 1
''')
        row, = self.inspect("GET")
        self.assertTrue(any("循环" in g for g in row["service_gaps"]))
        self.assertFalse(any("never_reached" in str(f) for f in row["service_facts"]))
        bounded, = self.inspect("GET", max_depth=0)
        self.assertTrue(any("深度" in g for g in bounded["service_gaps"]))
        self.assertTrue(all(f["kind"] == "service_call" for f in bounded["service_facts"]))
        unknown, = self.inspect("ANY")
        self.assertTrue(unknown.get("service_facts"))
        self.assertEqual(unknown["method"], "ANY")
        self.assertTrue(any("HTTP 方法未知" in gap for gap in unknown["service_gaps"]))
        self.assertTrue(all(row["execution_state"] == "unknown" for row in unknown["service_facts"]))

    def test_unproven_manager_is_not_a_django_persistence_fact(self):
        self.write("backend/items/views.py", '''from .services import execute
def handler(request):
    return execute()
''')
        self.write("backend/items/services.py", '''class Fake: pass
def execute():
    Fake.objects.create()
    return False
''')
        row, = self.inspect("POST")
        self.assertFalse(any(f["kind"] == "service_persistence" for f in row["service_facts"]))

    def test_unevaluated_nested_scope_and_async_target_are_not_expanded(self):
        self.write("backend/items/views.py", '''from .services import process
def handler(request):
    def never():
        return process()
    return process()
''')
        self.write("backend/items/services.py", 'async def process():\n    return 123 * 99\n')
        row, = self.inspect("GET")
        self.assertEqual(sum(f["kind"] == "service_call" for f in row["service_facts"]), 1)
        self.assertFalse(any(f["kind"] in ("service_return", "service_calculation") for f in row["service_facts"]))
        self.assertTrue(any("异步" in g for g in row["service_gaps"]))


    def test_pipeline_exposes_service_observations_without_auto_acceptance(self):
        from apps.requirements_mgmt.static_scanner import scan_repository
        from apps.requirements_mgmt.cross_verify import build_cross_verification, cluster_modules
        from apps.requirements_mgmt.prd_engine import synthesize_requirements
        from apps.requirements_mgmt.product_facts import build_index
        self.write("backend/items/urls.py", """
from django.urls import path
from .views import handler
urlpatterns = [path('api/items', handler)]
""")
        self.write("backend/items/views.py", """
from .services import tally
def handler(request):
    if request.method == "POST":
        return tally(request.data)
""")
        self.write("backend/items/services.py", """
def tally(data):
    if data["count"] < 1:
        return {"state": "invalid"}
    return data["count"] * 2
""")
        graph = scan_repository(self.root)
        graph.update(source_id=3)
        report = build_cross_verification([graph], {})
        modules = cluster_modules([graph], report)
        drafts, _ = synthesize_requirements(modules, [graph], {3: self.root}, include_unconfirmed=True)
        index = build_index([graph], {}, drafts, report, 3)
        candidates = [d for d in drafts if any(o.get("kind") == "service_source" for o in d.get("observations", []))]
        self.assertTrue(candidates)
        self.assertTrue(all(d["intent_status"] == "unconfirmed" for d in candidates))
        self.assertEqual(len(candidates), 1) # one existing operation, not a row for each service function
        self.assertTrue(candidates[0]["service_observation_count"])
        self.assertTrue(any("count" in d["content"] and any(e["file_path"].endswith("services.py") for e in d["evidences"]) for d in candidates))
        self.assertTrue(any(f["kind"] == "服务源码观察" and f["execution_state"] == "unknown" for f in index["facts"]))

    def test_caller_arguments_and_returned_calculation_reach_observable_field(self):
        self.write("backend/items/views.py", '''from .services import amount
def handler(request):
    quantity = request.data["count"]
    value = amount(quantity, multiplier=3)
    return {"total": value}
''')
        self.write("backend/items/services.py", '''def amount(n, multiplier=2):
    subtotal = n * multiplier
    return subtotal + 1
''')
        row, = self.inspect("POST")
        calls = [f for f in row["service_facts"] if f["kind"] == "service_call"]
        self.assertEqual(calls[0]["argument_origins"]["n"]["expression"], "request.data['count']")
        self.assertEqual(calls[0]["argument_origins"]["multiplier"]["expression"], "3")
        observed = next(f for f in row["service_facts"] if f["kind"] == "service_return"
                        and f["function"] == "handler")
        self.assertEqual(observed["field_origins"]["total"]["expression"], "request.data['count'] * 3 + 1")
        refs = {(p["file_path"], p["line_number"]) for p in observed["dataflow"]["source_anchors"]}
        self.assertIn(("backend/items/views.py", 3), refs)
        self.assertIn(("backend/items/services.py", 2), refs)
        self.assertIn(("backend/items/services.py", 3), refs)

    def test_branch_result_provenance_without_forcing_one_alternative(self):
        self.write("backend/items/views.py", '''from .services import classify
def handler(request):
    value = classify(request.data["size"])
    return {"classification": value}
''')
        self.write("backend/items/services.py", '''def classify(size):
    measured = size + 2
    if measured <= 4:
        return "small"
    return "large"
''')
        row, = self.inspect("POST")
        low = next(f for f in row["service_facts"] if f["kind"]=="service_return" and "small" in f["detail"])
        guard, = low["condition_sources"]
        self.assertTrue(guard["polarity"])
        self.assertEqual(guard["origin"]["expression"], "request.data['size'] + 2 <= 4")
        self.assertEqual(guard["line_number"], 3)
        response = next(f for f in row["service_facts"] if f["function"]=="handler" and f["kind"]=="service_return")
        data = response["field_origins"]["classification"]
        self.assertEqual(data["state"], "unresolved")
        self.assertNotIn("expression", data)
        self.assertEqual({x["line_number"] for x in data["return_anchors"]}, {4, 5})

    def test_branch_rebinding_unknown_and_dynamic_binding_fail_closed(self):
        self.write("backend/items/views.py", '''from .services import transform
def handler(request):
    initial = 1
    if request.data["mode"]:
        initial = 3
    return {"value": transform(initial)}
''')
        self.write("backend/items/services.py", '''def transform(value):
    return value * 2
''')
        row, = self.inspect("POST")
        call = next(f for f in row["service_facts"] if f["kind"]=="service_call")
        self.assertEqual(call["argument_origins"]["value"]["state"], "unresolved")
        self.write("backend/items/views.py", '''from .services import transform
def handler(request):
    return transform(*request.data)
''')
        row, = self.inspect("POST")
        self.assertFalse(any(f["kind"]=="service_return" for f in row["service_facts"]))
        self.assertTrue(any("参数绑定" in item for item in row["service_gaps"]))

