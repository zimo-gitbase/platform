from pathlib import Path
from tempfile import TemporaryDirectory

from django.test import SimpleTestCase

from apps.requirements_mgmt.discovery.python_routes import PythonRoutes
from apps.requirements_mgmt.discovery.sources import Root, SourceIndex
from apps.requirements_mgmt.discovery.trace import link_actions


class RegisteredRoutesTests(SimpleTestCase):
    def sources(self, files):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        base = Path(directory.name)
        for name, text in files.items():
            path = base / name
            path.parent.mkdir(exist_ok=True, parents=True)
            path.write_text(text)
        return SourceIndex([Root(2, "backend", base)])

    def test_nested_registration_and_drf_mixins_are_required(self):
        index = self.sources({
            "s/settings.py": "ROOT_URLCONF='s.urls'",
            "s/urls.py": """from django.urls import path, include
urlpatterns = [path('portal/',include('s.resources'))]
urlpatterns = [path('',include((urlpatterns, 'site')))]""",
            "s/resources.py": """from django.urls import path, include
from . import api as registry
urlpatterns=[path('labels/',include(registry.r.urls))]""",
            "s/api.py": """from rest_framework.routers import SimpleRouter
from rest_framework import mixins, viewsets
from rest_framework.decorators import action
class Items(viewsets.GenericViewSet, mixins.ListModelMixin, mixins.RetrieveModelMixin):
    @action(detail=True,methods=['post'])
    def check(self,request): pass
r=SimpleRouter()
r.register('',Items)
other=SimpleRouter()
other.register('foo',Items)""",
        })
        routes = PythonRoutes(index)
        endpoint, desc = routes.lookup({"method":"GET","path":"/portal/labels/"})
        self.assertEqual(endpoint.action,"list")
        self.assertEqual(desc["source"]["symbol"], "Items.list")
        self.assertEqual([r["line"] for r in desc["registration"]], [1,3,2,3,7,8,4])
        self.assertEqual(routes.lookup({"method":"POST","path":"/portal/labels/2/check/"})[0].action, "check")
        for method, path in [("GET","/labels/"),("GET","/portal/labels/foo/2/"),("POST","/portal/labels/")]:
            self.assertEqual(routes.lookup({"method":method,"path":path})[1]["status"],"unmatched")

    def test_django_method_declarations_no_assumption_about_unannotated_handler(self):
        index = self.sources({"settings.py":"ROOT_URLCONF='urls'", "urls.py":"""
from django.urls import path
from django.views.decorators.http import require_POST
@require_POST
def submit(request): pass
def unknown(request): pass
urlpatterns=[path("a",submit),path("b",unknown)]
"""})
        routes = PythonRoutes(index)
        self.assertEqual([(r.method,r.template) for r in routes.endpoints], [("POST","/a")])
        self.assertEqual(routes.gaps[0]["reason"],"method_unresolved")

    def test_mounted_api_router_and_blueprint(self):
        index = self.sources({"main.py":"""
from fastapi import FastAPI
from core import api
from flask import Flask, Blueprint
app=FastAPI()
app.include_router(api, prefix='/v1')
second=Flask(__name__)
bp=Blueprint('data',__name__,url_prefix='/data')
@bp.route('/rows/<int:pk>',methods=['PATCH'])
def update(): pass
second.register_blueprint(bp)
""", "core.py":"""
from fastapi import APIRouter
api=APIRouter(prefix="/v2")
other=APIRouter()
@api.get('/detail/{key}')
def detail(key: str): pass
@other.get('/hidden')
def hidden(): pass"""})
        routes = PythonRoutes(index)
        self.assertEqual(routes.lookup({"method":"GET","path":"/v1/v2/detail/3"})[0].node.name,"detail")
        self.assertEqual(routes.lookup({"method":"PATCH","path":"/data/rows/5"})[0].node.name,"update")
        self.assertEqual(len(routes.endpoints),2)
        self.assertIsNone(routes.lookup({"method":"PATCH","path":"/data/rows/not-int"})[0])

    def test_multiple_services_never_resolved_by_filename(self):
        source = """from flask import Flask
app=Flask(__name__)
@app.route('/report')
def view():pass"""
        index = self.sources({"one/app.py":source, "two/app.py":source, "syntax.py":"def broken("})
        trace = link_actions(index, {"revision": 3, "interaction_trace":{"capture":"chromium","actions":[
            {"handlers":[], "requests":[{"method":"GET","path":"/report","basis":"trusted_event_initiator",
                                        "request_id":"1"}]}]}})
        row = trace["actions"][0]["requests"][0]
        self.assertEqual(row["implementation"]["status"],"ambiguous")
        self.assertEqual(len(trace["unlinked_endpoints"]),2)
        self.assertEqual(trace["route_gaps"][0]["reason"],"python_not_parsed")

    def test_only_declarations_are_read_never_executed(self):
        index = self.sources({"router.py":"raise AssertionError('this module must never run')\n@app.get('/x')\ndef unknown():pass"})
        self.assertFalse(PythonRoutes(index).endpoints)
