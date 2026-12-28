from unittest import TestCase

from apps.requirements_mgmt.static_scanner import _extract_code_routes


class RouteSourceBoundaryTest(TestCase):
    def test_python_ast_routes_exclude_comments_strings_and_docstrings(self):
        source = '''"""Examples:
@app.get("/commented-doc")
def example(): pass
u.pathname == '/api/not-a-branch'
"""
from django.urls import path, re_path
# path("api/ignored-comment", ghost)
# u.pathname === '/api/not-a-comment-route'
sample = """{'/api/not-a-table': missing}
@app.post("/fake-string")
path("api/fake-string", handler)
"""
raw = r'path("api/raw-string", x)'
f = f"""@app.get("/fake-f-string")"""
go = 'app.GET("/api/embedded-go")'
urlpatterns = [
    path("api/real/", views.read),
    re_path(r"^api/records/$", views.records),
]
# 中文说明；这些行号必须保持真实
@app.get("/live")
async def read(request):
    """@app.put('/fake-handler-doc')"""
    return {}
@bp.route(
    "/orders",
    methods=["POST"],
)
def create(request):
    return {}
'''
        rows = _extract_code_routes("urls.py", source, source.splitlines())
        self.assertEqual({(r["path"], r["method"], r["platform"]) for r in rows}, {
            ("/api/real/", "ANY", "django"), ("/api/records/", "ANY", "django"),
            ("/live", "GET", "python_api"), ("/orders", "ANY", "python_api"),
        })
        for row in rows:
            line = source.splitlines()[row["line_number"] - 1].strip()
            self.assertTrue(line.startswith(("path(", "re_path(", "@app.get(", "@bp.route(")),
                (row["path"], line))

    def test_non_python_route_styles_not_regressed(self):
        targets = {
            "server.js": ("router.post('/api/real', handler);\n"
                "if (url.pathname === '/api/dispatch') {}\n"
                "const paths = {'/api/mapped':handler};",
                {("POST", "/api/real"), ("ANY", "/api/dispatch"), ("ANY", "/api/mapped")}),
            "app.go": ('r.GET("/api/live", handler)', {("GET", "/api/live")}),
            "Controller.java": ('@PostMapping("/api/create")', {("POST", "/api/create")}),
            "server.rs": ('#[get("/api/read")]', {("GET", "/api/read")}),
        }
        for path, (source, expected) in targets.items():
            with self.subTest(path=path):
                rows = _extract_code_routes(path, source, source.splitlines())
                self.assertEqual({(r["method"], r["path"]) for r in rows}, expected)

    def test_malformed_python_does_not_fall_back_to_guessing(self):
        text = '# @app.get("/sample")\n"""unfinished'
        self.assertEqual(_extract_code_routes("app.py", text, text.splitlines()), [])
