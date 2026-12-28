"""Static, source-only regressions; none execute a discovered application or send HTTP."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from apps.requirements_mgmt.static_scanner import _TS_LANG_CACHE, scan_repository


def scan(sources, role="frontend"):
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        for path, content in sources.items():
            target = root / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content, encoding="utf-8")
        return scan_repository(root, role=role)


def pairs(graph, file=None):
    return {(r["method"], r["path"]) for r in graph["frontend_calls"]
            if file is None or r["file_path"] == file}


class TransportTests(TestCase):
    def test_aliased_cross_module_request_and_script_setup_with_exact_anchors(self):
        sources = {
            "src/net.ts": "const root = '/v4'\nexport function transport(p: string, o: RequestInit = {}) {\n"
                          "  return window.fetch(root + p, { ...o, headers: {} })\n}\n",
            "src/services/index.ts": "import {transport as issue} from '../net'\nexport const catalog={\n"
                "  load: (id: number) => issue(`/ledgers/${id}`),\n"
                "  create: (data: object) => issue('/ledgers', {method:'POST', body:JSON.stringify(data)}),\n"
                "  async edit(id: number) {return issue(`/ledgers/${id}`, {method:'PATCH'})}\n}\n",
            "src/pages/Ledger.vue": "<template><h1>Ledger</h1></template>\n\n<script setup lang=\"ts\">\n"
                "import { catalog as service } from '../services'\nconst onEdit = (id: number) => service.edit(id)\n"
                "service.load(selected)\nservice.create({})\n</script>\n",
        }
        # The bundled wheels must work even without a language-pack cache or network.
        with patch.dict(_TS_LANG_CACHE, {}, clear=True), patch("tree_sitter_language_pack.get_language",
                side_effect=AssertionError("JS/TS grammar download attempted")) as offline:
            graph = scan(sources)
            offline.assert_not_called()
        file = "src/pages/Ledger.vue"
        self.assertEqual(pairs(graph, file), {("PATCH", "/v4/ledgers/{param}"), ("GET", "/v4/ledgers/{param}"),
                                             ("POST", "/v4/ledgers")})
        site = next(x for x in graph["frontend_calls"] if x["file_path"] == file and x["method"] == "PATCH")
        self.assertEqual([(a["file_path"], a["line_number"]) for a in site["call_chain"]],
                         [(file, 5), ("src/services/index.ts", 5), ("src/net.ts", 3)])
        self.assertEqual(site["caller"], "onEdit")
        self.assertEqual(site["call_chain"][-1]["caller"], "transport")
        for a in site["call_chain"]:
            self.assertEqual(a["snippet"], sources[a["file_path"]].splitlines()[a["line_number"]-1].strip())
        self.assertEqual(next(f for f in graph["files"] if f["file_path"] == file)["call_count"], 3)
        self.assertFalse(graph["frontend_transport_gaps"])

    def test_method_order_dynamic_options_and_nested_decoy_keys(self):
        graph = scan({"src/operations.js": """
            const BASE='/inbox';
            function call(p,o={}) { return fetch(BASE+p, {...o, headers: {method:'DELETE'}}) }
            call('/a')
            call('/b',{method:'patch',body:{method:'POST'}})
            call('/c',{...unknown, method:'PUT'})
            call('/d',{method:'POST',...unknown})
            call('/e',{headers:{method:'PUT'}})
            call('/f',{method: chooseVerb()})
            call('/g',unknown)
            function distinct(p, o={method:'POST'}) {return fetch(p,o)}
            distinct('/explicit-undefined', undefined)
            call('/bracket', {['method']:'PATCH'})
            call('/h',{method:'POST',['unknown'+key]:1})
            const opts={method:'POST'}; externalMutator(opts); call('/escaped',opts)
            function observe(p,o={}) {const alias=o; alias.method='PATCH'; return fetch(p,o)}
            observe('/changed',{method:'POST'})
            function mutate(o) { o.method='PATCH' }
            function indirect(p, o={}) { mutate(o); return fetch(p,o) }
            indirect('/changed-again',{method:'POST'})
            """})
        self.assertEqual(pairs(graph), {("GET","/inbox/a"), ("PATCH","/inbox/b"),
                                       ("PUT","/inbox/c"), ("GET","/inbox/e"),
                                       ("POST","/explicit-undefined"), ("PATCH","/inbox/bracket")})
        self.assertGreater(graph["frontend_transport_unresolved"]["count"], 0)
        self.assertTrue(any("escaped" in r["snippet"] for r in graph["frontend_transport_unresolved"]["examples"]))

    def test_unrelated_bindings_unknown_paths_shadows_and_wrong_imports(self):
        graph = scan({
            "net.js": "export const svc = { list: () => fetch('/catalog') }",
            "other.js": "export const svc = { list: x => x }",
            "view.js": """
                import {svc as tools} from './net'
                import {svc as other} from './other'
                tools.list()
                other.list('/false-import')
                function fake(tools) { tools.list('/shadow') }
                function fakeGlobal(fetch) { fetch('/not-native') }
                function entirelyLocal() {const client={get:(x)=>x}; client.get('/not-http')}
                function req(p) {return 1}; req('/fake-name')
                const unknownHost = getRoot(); fetch(unknownHost + '/wrong')
                fetch(`/rows/${chooseRoute()}`)
                fetch(`/prefix${id}/items`)
                fetch(`/rows/${id}/lines?sort=${encodeURIComponent(term)}`)
                fetch('/shared' + (q ? '?' + q : ''))
                fetch('/optional' + (q ? '?' + q : '') + '/ambiguous')
                fetch('//third-party/other')
                """,
            "tests/fixture.js": "fetch('/injected-fixture')",
            "src/guide.py": "# fetch('/api/illustration')\n# invoke('not_an_ipc_call')\n",
        })
        self.assertEqual(pairs(graph,"view.js"), {("GET", "/catalog"), ("GET", "/rows/{param}/lines"), ("GET", "/shared")})
        self.assertNotIn(("GET", "/injected-fixture"), pairs(graph))
        self.assertFalse(pairs(graph, "src/guide.py"))
        self.assertEqual(sum(c["file_path"]=="view.js" and c["path"]=="/catalog" for c in graph["frontend_calls"]), 1)

    def test_real_statement_not_comments_or_other_script_type(self):
        graph=scan({"page.html": "<!--<script>fetch('/comment')</script>-->\n"
                    "<script type='application/json'>fetch('/json')</script>\n"
                    "<script>/* fetch('/block') */ const note=\"fetch('/string')\";\nfetch('/legit')</script>"})
        self.assertEqual(pairs(graph), {("GET", "/legit")})
        self.assertEqual(graph["frontend_calls"][0]["line_number"], 4)

    def test_named_export_default_namespace_axios_and_native_xhr(self):
        graph=scan({
            "svc.js": "import http from 'axios'; const send={create:(body)=>http.post('/bills',body)}; export {send as default}",
            "read.js": "import * as src from './svc'; src.default.create({});\n"
                       "const r=new XMLHttpRequest();r.open('HEAD','/meta');\n"
                       "const file={open:(m,p)=>p};file.open('GET','/not-http');"})
        self.assertEqual(pairs(graph, "read.js"), {("POST", "/bills"), ("HEAD", "/meta")})

    def test_query_builder_is_proven_by_its_return_not_its_name(self):
        graph = scan({"q.ts": """
            const s = (input: any) => input.ok ? '?term=' + input.term : ''
            function build(i: number) { return `/entries/${i}` }
            function incomplete(i: number) { if(i) return '?ok' }
            async function notAString(i: number) { return '?ok' }
            function unrestricted() { return selectAtRuntime() }
            function read(id: number, params: any) { return fetch(build(id) + s(params)) }
            read(7, opts)
            fetch('/unknown'+unrestricted())
            fetch('/implicit'+incomplete(n))
            fetch('/async'+notAString(n))
            """})
        self.assertEqual(pairs(graph), {("GET","/entries/{param}"), ("GET","/entries/7")})
        self.assertEqual(graph["frontend_transport_unresolved"]["count"], 3)

    def test_ambiguous_import_and_replaced_object_method_are_not_called(self):
        graph = scan({"n.js":"export const net={load:()=>fetch('/js')}",
                      "n.ts":"export const net={load:()=>fetch('/ts')}",
                      "other.js":"export const other={load:()=>fetch('/other')}",
                      "p.ts":"import {net} from './n'; import type {other} from './other'; net.load(); other.load();",
                      "q.ts":"import {other} from './other'; const alias=other; alias.load=()=>1; other.load();"})
        self.assertFalse(pairs(graph, "p.ts"))
        self.assertFalse(pairs(graph, "q.ts"))

