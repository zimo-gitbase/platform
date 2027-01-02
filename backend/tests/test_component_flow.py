from pathlib import Path
from tempfile import TemporaryDirectory
from django.test import SimpleTestCase

from apps.requirements_mgmt.discovery.javascript import ComponentFlow
from apps.requirements_mgmt.discovery.sources import Root, Point, SourceIndex


class ComponentFlowTests(SimpleTestCase):
    def flow(self, text, *, needle, files=None, filename="app.js"):
        with TemporaryDirectory() as td:
            folder = Path(td)
            for name, code in {filename: text, **(files or {})}.items():
                (folder / name).write_text(code)
            index = SourceIndex([Root(1, "frontend", folder)])
            doc = index.files[(1, filename)]
            before = text[:text.index(needle)]
            line = before.count("\n")+1
            col = len(before.split("\n")[-1].encode("utf-16-le"))//2+1
            point = Point(doc, line, col, 0, len(text))
            return ComponentFlow(index).describe([point, point])

    def test_keeps_inferred_effects_separate_from_real_runtime_location(self):
        flow = self.flow("""
class Lookup {
  onChange(value) {
    this.matches = this.items.filter(item => item.score >= value);
    if (value && this.matches.length > 0) { this.show() } else { this.hide() }
  }
  show() { this.visible = true }
  hide() { this.visible = false }
}""", needle="this.matches =")
        self.assertEqual([(f["source"]["symbol"], f["basis"]) for f in flow["functions"]],
                         [("Lookup.onChange", "runtime_frame"), ("Lookup.show", "static_inference"),
                          ("Lookup.hide", "static_inference")])
        guards = [r for r in flow["rules"] if r["kind"]=="guard"]
        self.assertEqual([r["branch"] for r in guards], [True,False])
        self.assertEqual([c["conditions"][0]["branch"] for c in flow["calls"]], [True,False])
        self.assertEqual(flow["rules"][0]["condition"],"item.score >= value")
        self.assertTrue(all(r["execution"]=="unknown" for r in flow["rules"]+flow["calls"]))

    def test_relative_import_typescript_renamed_symbol_and_exception(self):
        flow = self.flow("import { check as allowed } from './rule';\nconst run = (s: string) => allowed(s);",
                         needle="allowed(s)", filename="page.ts",
                         files={"rule.ts": "export function check(value: string) { if(value.length < 3) throw Error(); }"})
        call, = flow["calls"]
        self.assertEqual(call["callee"]["symbol"],"check")
        self.assertEqual(call["caller"]["line"],2)
        self.assertEqual(call["basis"],"relative_import")
        self.assertEqual(flow["rules"][0]["source"]["file"],"rule.ts")
        self.assertEqual(flow["rules"][0]["function_basis"],"static_inference")

    def test_dynamic_loader_and_missing_export_never_matched_by_name(self):
        flow = self.flow("""import { view } from "./other"
function run(i) { dispatcher("lazy.js", "view"); window[i](); view(); }""", needle="dispatcher",
                         files={"other.js":"function view() { return true; }", "lazy.js":"function view(){}"})
        self.assertFalse(flow["calls"])
        self.assertEqual(set(flow["gaps"]), {"dynamic_dispatch","lazy_module_unconfirmed"})

    def test_shadowed_name_and_nested_callback_do_not_count_as_direct_call(self):
        flow = self.flow("""function reset(){ if(1) throw Error() }
function run(reset){ reset(); setTimeout(()=>{if(2) reset()},2) }""", needle="reset();")
        self.assertFalse(flow["calls"])
        self.assertFalse(flow["rules"])

    def test_retains_catch_fallback_but_drops_potentially_sensitive_condition(self):
        flow = self.flow("""function read(){
  if (sessionToken !== 'not_a_real_token') doSomething();
  return fetch("/list").catch(e=>{ console.warn(e); return []; });
}""", needle="fetch")
        rule, = flow["rules"]
        self.assertEqual((rule["kind"],rule["effect"]),("exception","返回 []"))
        self.assertNotIn("not_a_real_token",str(flow))

    def test_cycles_stop_at_seen_functions_and_preserve_enclosing_condition(self):
        flow = self.flow("""function a(){ b() }
function b(){ if(enabled) { if(!ready) return false; a() } }""", needle="b()")
        self.assertEqual(len(flow["functions"]), 2)
        self.assertEqual(flow["rules"][0]["context"],[{"condition":"(enabled)","branch":True}])

    def test_same_paths_in_different_roots_and_unsupported_external_import(self):
        flow = self.flow("import {cache} from 'other'; function run() { cache(); }",needle="cache();",
                         files={"other.js":"export function cache(){return 1}"})
        self.assertFalse(flow["calls"])

    def test_explicit_rest_path_and_bound_argument_keep_static_evidence(self):
        flow=self.flow("""
function load(path) { return fetch(base + "/rest/v1/" + path); }
function run(id) {
  return load(`entries?account_id=eq.${id}`);
}
""",needle="return load")
        ref,=flow["rest_table_references"]
        self.assertEqual(ref["table"],"entries")
        self.assertEqual(ref["basis"],"bound_static_rest_path")
        self.assertEqual(ref["execution"],"unknown")
        self.assertEqual(ref["callsite"]["symbol"],"run")
        self.assertEqual(ref["source"]["symbol"],"load")
        self.assertNotIn("account_id",str(ref))

    def test_unresolved_suffix_and_shadowed_fetch_do_not_make_table_claim(self):
        flow=self.flow("""
function read(name) { fetch(base+"/rest/v1/"+name); fetch("/rest/v1/partial"+name); }
""",needle="fetch")
        self.assertFalse(flow["rest_table_references"])
        flow=self.flow("function run(fetch) { fetch('/rest/v1/entries'); }",needle="fetch('/")
        self.assertFalse(flow["rest_table_references"])
        flow=self.flow("function run(){ fetch('/rest/v1/entries?secret=value'); }",needle="fetch")
        self.assertEqual(flow["rest_table_references"][0]["table"],"entries")
        self.assertNotIn("secret",str(flow["rest_table_references"]))
