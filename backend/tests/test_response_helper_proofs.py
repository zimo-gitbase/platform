from pathlib import Path
from tempfile import TemporaryDirectory
from django.test import SimpleTestCase

from apps.requirements_mgmt.cross_verify import build_cross_verification, cluster_modules
from apps.requirements_mgmt.prd_engine import synthesize_requirements
from apps.requirements_mgmt.static_scanner import scan_repository


class WrapperProofTests(SimpleTestCase):
    def setUp(self):
        tmp=TemporaryDirectory(); self.addCleanup(tmp.cleanup); self.root=Path(tmp.name)
        (self.root/"app").mkdir()
        (self.root/"app/urls.py").write_text('from django.urls import path\nfrom .views import books\nurlpatterns=[path("api/books/",books)]\n')
        (self.root/"app/http.py").write_text('''
from django.http import JsonResponse as Packet

def reject(message, *, code=422):
    return Packet({"error":message}, status=code)

def fake(message, status=400):
    return {"error":message,"status":status}

def varying(message, status=400):
    if message:
        return Packet({"error":message}, status=status)
    return Packet({},status=200)
''')

    def scan(self, content):
        (self.root/"app/views.py").write_text(content)
        graph=scan_repository(self.root); graph["source_id"]=1
        return graph

    def test_resolves_actual_wrapper_default_explicit_status_and_anchors(self):
        graph=self.scan('''
from .http import reject as stop
def books(request):
    if request.method != "POST":
        return stop("方法不符",code=405)
    if not request.POST.get("title"):
        return stop("缺少书名")
    if not isinstance(request.POST.get("items"),list):
        return stop("条目格式错误",code=409)
''')
        route, = (x for x in graph["backend_routes"] if x["path"]=="/api/books/")
        self.assertEqual((route["method"],route["method_scope_complete"]),("POST",True))
        first, second=route["conditions"]
        self.assertEqual((first["condition"],first["http_status"],first["message"]),("not request.POST.get('title')",422,"缺少书名"))
        self.assertEqual((first["line_number"],first["outcome_line"]),(6,7))
        self.assertTrue(any(x=={"file_path":"app/http.py","line_number":4,"kind":"helper_default"} for x in first["status_evidence"]))
        self.assertTrue(any(x["file_path"]=="app/http.py" and x["line_number"]==5 and x["kind"]=="http_response" for x in first["status_evidence"]))
        self.assertEqual(second["http_status"],409)
        self.assertIn("isinstance",second["condition"])
        self.assertEqual(second["message"],"条目格式错误")
        report=build_cross_verification([graph])
        drafts,_=synthesize_requirements(cluster_modules([graph],report),[graph],{1:self.root},include_unconfirmed=True)
        branch=next(x for x in drafts if x.get("rule",{}).get("http_status")==422)
        self.assertIn("缺少书名",branch["content"])
        self.assertIn("app/http.py:5",branch["content"])
        self.assertEqual(branch["intent_status"],"unconfirmed")

    def test_unknown_dynamic_shadowed_and_fake_calls_are_not_http_proof(self):
        for content in (
            'from .http import fake as stop',
            'from .http import varying as stop',
            'from outside import stop',
            'from .http import reject as stop\nstop = other',
            'from .http import reject as stop\nfrom .http import fake as stop',
        ):
            g=self.scan(content+'\ndef books(request):\n    if not request.POST.get("title"):\n        return stop("缺失",status=403)\n')
            self.assertFalse(next(x for x in g["backend_routes"] if x["path"]=="/api/books/")["conditions"])
        for call in ['stop("缺失",code=unknown)','stop("缺失",**options)']:
            g=self.scan('from .http import reject as stop\ndef books(request):\n    if not request.POST.get("title"):\n        return '+call+'\n')
            self.assertFalse(next(x for x in g["backend_routes"] if x["path"]=="/api/books/")["conditions"])
        g=self.scan('from .http import reject as stop\ndef books(request,stop):\n    if not request.POST.get("title"):\n        return stop("缺失",code=422)\n')
        self.assertFalse(next(x for x in g["backend_routes"] if x["path"]=="/api/books/")["conditions"])

    def test_dynamic_or_sensitive_message_is_not_copied(self):
        for expr in ('f"异常 {detail}"','"credential=hidden"'):
            g=self.scan('from .http import reject as stop\ndef books(request):\n    if not request.POST.get("title"):\n        return stop('+expr+')\n')
            rule,=next(x for x in g["backend_routes"] if x["path"]=="/api/books/")["conditions"]
            self.assertEqual(rule["http_status"],422)
            self.assertNotIn("message",rule)
