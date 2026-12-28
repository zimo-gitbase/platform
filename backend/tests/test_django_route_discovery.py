from pathlib import Path
from tempfile import TemporaryDirectory

from django.test import SimpleTestCase

from apps.requirements_mgmt.cross_verify import build_cross_verification, cluster_modules
from apps.requirements_mgmt.prd_engine import synthesize_requirements
from apps.requirements_mgmt.product_facts import build_index
from apps.requirements_mgmt.static_scanner import scan_repository


class DjangoFunctionDiscoveryTests(SimpleTestCase):
    def test_cross_file_imports_and_method_specific_evidence(self):
        with TemporaryDirectory() as d:
            root = Path(d)
            (root / "backend/config").mkdir(parents=True)
            (root / "backend/catalog").mkdir()
            (root / "backend/catalog/views.py").write_text('''
from django.http import JsonResponse

def fail(message, status=400):
    return JsonResponse({"error":message},status=status)

def records(request):
    """查看记录。"""
    if request.method == "GET":
        if request.GET.get("limit") == "0":
            return fail("invalid", status=400)
        return ok({"state": "listed"})
    if request.method == "POST":
        if not request.user.is_staff:
            return fail("denied", status=403)
        return ok({"state": "created"})
    return fail("method", status=405)

def uncertain(request):
    return ok({})

def restricted(request):
    if request.method != "POST":
        return fail("method", status=405)
    if request.GET.get("value") == "empty":
        return fail("invalid", status=422)
    return ok({})
''')
            (root / "backend/config/urls.py").write_text('''
from django.urls import path
from catalog import views as handlers
from catalog.views import restricted as write
urlpatterns = [
    path("api/records/", handlers.records),
    path("api/uncertain/", handlers.uncertain),
    path("api/special/", write),
    path("api/missing/", handlers.absent),
]
''')
            graph = scan_repository(root)
            graph["source_id"] = 1
            by = {(x["path"],x["method"]):x for x in graph["backend_routes"]}
            get = by["/api/records/","GET"]
            post = by["/api/records/","POST"]
            self.assertEqual(get["file_path"],"backend/catalog/views.py")
            self.assertEqual(get["route_declaration"]["file_path"],"backend/config/urls.py")
            self.assertFalse(get["method_scope_complete"])
            self.assertEqual([r["http_status"] for r in get["conditions"] if r["kind"]=="guard"],[400])
            self.assertEqual([r["http_status"] for r in post["conditions"] if r["kind"]=="guard"],[403])
            self.assertEqual([r["http_status"] for r in by["/api/special/","POST"]["conditions"] if r["kind"]=="guard"],[422])
            self.assertTrue(by["/api/special/","POST"]["method_scope_complete"])
            self.assertIn(("/api/uncertain/","ANY"),by)
            self.assertIn(("/api/missing/","ANY"),by)
            runtime={"network":[{"method":"GET","path":"/api/records","status":200}]}
            report=build_cross_verification([graph], runtime)
            endpoint=next(x for x in report["endpoints"] if x["path"]=="/api/records" and x["method"]=="GET")
            self.assertEqual(endpoint["status"],"verified_be_runtime")
            drafts,_=synthesize_requirements(cluster_modules([graph],report),[graph],{"fullstack":root},include_unconfirmed=True)
            index=build_index([graph],runtime,drafts,report,1)
            self.assertTrue(any(x["kind"]=="路由声明" and x["operation"]=="GET /api/records" for x in index["facts"]))
            self.assertTrue(any(x.get("rule",{}).get("http_status")==400 and x["methods"]==["GET"] for x in drafts))
            self.assertTrue(any(x.get("rule",{}).get("http_status")==403 and x["methods"]==["POST"] for x in drafts))

    def test_relative_import_and_ambiguous_module_fail_closed(self):
        with TemporaryDirectory() as d:
            root=Path(d)
            for folder in ("a/catalog","b/catalog"):
                (root/folder).mkdir(parents=True)
                (root/folder/"views.py").write_text('from django.http import JsonResponse\ndef fail(message, status=400):\n    return JsonResponse({"error":message},status=status)\ndef get(request):\n    if request.method != "GET":\n        return fail("method", status=405)\n    return ok({})\n')
            (root/"a/catalog/urls.py").write_text('from . import views\nurlpatterns=[path("api/local", views.get)]')
            (root/"urls.py").write_text('from catalog import views\nurlpatterns=[path("api/ambiguous", views.get)]')
            graph=scan_repository(root)
            by={(r["path"],r["method"]):r for r in graph["backend_routes"]}
            self.assertIn(("/api/local","GET"),by)
            self.assertIn(("/api/ambiguous","ANY"),by)
