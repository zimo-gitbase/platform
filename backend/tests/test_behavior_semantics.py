"""No stored requirements, stored test examples, LLM or remote runtime used."""
from pathlib import Path
from tempfile import TemporaryDirectory

from django.test import SimpleTestCase

from apps.requirements_mgmt.behavior_semantics import SourceReader, condition_checks, endpoint_behavior
from apps.requirements_mgmt.cross_verify import build_cross_verification, cluster_modules
from apps.requirements_mgmt.prd_engine import assemble_prd_markdown, synthesize_requirements
from apps.requirements_mgmt.static_scanner import scan_repository


def from_repo(root):
    graph = scan_repository(root, role="fullstack")
    graph["source_id"] = 7
    for f in graph["files"]:
        f["source_id"] = 7
    report = build_cross_verification([graph])
    modules = cluster_modules([graph], report)
    drafts, _ = synthesize_requirements(modules, [graph], {7: root}, include_unconfirmed=True)
    return {(x["methods"][0],x["target_ref"]):x for x in drafts if x.get("methods") and not x.get("rule")}


class BehaviorSemantics(SimpleTestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_two_unrelated_real_handlers_with_the_same_url(self):
        src = '''
from fastapi import FastAPI
app=FastAPI()
@app.get("/api/meter")
def read_depth(depth: int):
    """读取样本深度"""
    def unrelated():
        return {"never_published": 4}
    return {"measured": depth}
'''
        target = self.root / "main.py"
        target.write_text(src)
        depth = from_repo(self.root)["GET","/api/meter"]
        self.assertIn("读取样本深度", depth["title"])
        self.assertIn("实际响应字段 measured", depth["acceptance_criteria"])
        self.assertIn("形参 depth", depth["acceptance_criteria"])
        self.assertNotIn("never_published", str(depth["observations"]))
        shape = next(x for x in depth["observations"] if x["kind"] == "source_projection")
        self.assertIn('"measured"', src.splitlines()[shape["line_number"]-1])
        target.write_text(src.replace("读取样本深度", "核对印张数量").replace("depth", "sheets").replace("measured","print_total"))
        paper = from_repo(self.root)["GET","/api/meter"]
        self.assertIn("核对印张数量", paper["title"])
        self.assertNotIn("depth", str(paper["observations"]))
        self.assertIn("print_total", paper["acceptance_criteria"])
        self.assertEqual(depth["origin_key"], paper["origin_key"])
        self.assertEqual((paper["semantic_kind"],paper["intent_status"]),("behavior_candidate","unconfirmed"))

    def test_no_cross_method_docs_or_shapes_and_no_wrapper_contract(self):
        path = self.root / "views.py"
        src = '''def edition(request):
    """GET：读取页数；POST：提交勘误。"""
    if request.method == "GET":
        return pack({"pages": 2})
    if request.method == "POST":
        return pack({"submitted": True})
    return {"unused": True}
'''
        path.write_text(src)
        def spec(method):
            impl = dict(source_id=7,repo_role="fullstack",method=method,platform="django",handler="edition",
                        file_path="views.py",line_number=1)
            ep = dict(path="/editions", method=method, implementations=[impl])
            return endpoint_behavior(ep, SourceReader({7:self.root}), {})
        get, post, unknown = map(spec, ["GET","POST","ANY"])
        self.assertIn("读取页数", get["title"])
        self.assertNotIn("提交勘误", str(get))
        self.assertIn("提交勘误", post["title"])
        self.assertNotIn("pages", str(post))
        self.assertNotIn("unused",str(get))
        self.assertTrue(any(v["kind"]=="source_return_argument" and v["fields"]==["submitted"] for v in post["observations"]))
        self.assertFalse(any("runtime_" in v["kind"] for v in post["observations"]))
        self.assertEqual(unknown["semantic_kind"], "technical_lead")
        self.assertFalse(any(v["kind"].startswith("source_return") for v in unknown["observations"]))

    def test_passive_runtime_fields_do_not_imply_feature_or_acceptance(self):
        ep = dict(method="GET", path="/api/records", rt_statuses=[200],
                  rt_actions=["initial_load", "阅读目录"], rt_response_keys=["row_count","token[redacted]"],
                  query_keys=["page"],body_keys=["cookie"])
        spec = endpoint_behavior(ep,SourceReader({}),{})
        self.assertEqual(spec["semantic_kind"],"technical_lead")
        self.assertIn("row_count"," ".join(spec["checks"]))
        self.assertIn("page"," ".join(spec["checks"]))
        self.assertTrue(any("页面空闲" in s for s in spec["checks"]))
        self.assertNotIn("initial_load", str(spec))
        self.assertNotIn("token",str(spec))
        self.assertNotIn("cookie",str(spec))
        self.assertNotIn("200"," ".join(spec["checks"]))
        self.assertTrue(any("不代表业务验收通过" in v["detail"] for v in spec["observations"]))

    def test_unimplemented_declaration_is_not_an_implemented_behavior(self):
        source = 'from fastapi import FastAPI\napp=FastAPI()\n@app.get("/api/finish")\ndef finish():\n    """整理分拣记录"""\n    raise NotImplementedError()\n'
        (self.root / "main.py").write_text(source)
        row = from_repo(self.root)["GET", "/api/finish"]
        self.assertEqual(row["semantic_kind"], "technical_lead")
        self.assertIn("实现缺口",row["title"])
        gap, = (o for o in row["observations"] if o["kind"]=="implementation_gap")
        self.assertIn("NotImplementedError",source.splitlines()[gap["line_number"]-1])

    def test_identity_file_and_line_are_all_required(self):
        src = 'def other(request):\n    """隐藏工序"""\n    return {"wrong_key": 4}\n'
        (self.root/"v.py").write_text(src)
        impl = dict(method="GET",source_id=4,file_path="v.py",line_number=1,handler="other",repo_role="backend")
        ep = dict(method="GET",path="/x",implementations=[impl])
        for source, file, line, name in [(8,"v.py",1,"other"),(4,"v.py",3,"other"),(4,"v.py",1,"unrelated"),(4,"../q.py",1,"other")]:
            ep["implementations"] = [{**impl,"source_id":source,"line_number":line,"handler":name,"file_path":file}]
            got = endpoint_behavior(ep,SourceReader({4:self.root,"backend":self.root}),{})
            self.assertNotIn("wrong_key", str(got))
            self.assertNotIn("隐藏工序", str(got))
            self.assertEqual(got["semantic_kind"], "technical_lead")

    def test_only_explicit_control_in_same_setup_component_and_call_scope(self):
        source = '''<template>
  <button @click="preview"><i />预览印样</button>
  <button @click="discard">丢弃印样</button>
  <button @click="preview">{{ title }}</button>
  <div v-for="preview in other"><button @click="preview">同名局部变量</button></div>
  <button @click="previewElsewhere">另一个按钮</button>
</template>
<script setup>
function preview() { api.sheet(); }
function discard() { api.drop(); }
</script>'''
        (self.root/"Panel.vue").write_text(source)
        def behavior(caller, line, sid=4):
            ep = {"method":"GET","path":"/sheets","call_sites":[
                {"file_path":"Panel.vue","source_id":sid,"line_number":line,"method":"GET","caller":caller}]}
            return endpoint_behavior(ep, SourceReader({4:self.root}), {})
        got = behavior("preview",9)
        self.assertIn("预览印样", got["title"])
        self.assertIn("GET /sheets", " ".join(got["checks"]))
        self.assertEqual(got["semantic_kind"], "behavior_candidate")
        obs, = (o for o in got["observations"] if o["kind"] == "ui_event_binding")
        self.assertEqual((obs["line_number"],obs["call_line"],obs["source_id"]), (2,9,4))
        self.assertNotIn("丢弃印样", str(got))
        self.assertNotIn("同名局部变量", str(got))
        self.assertNotIn("另一个按钮", str(got))
        for args in [("",9), ("preview",2), ("preview",9,8)]:
            self.assertNotIn("预览印样", str(behavior(*args)))

    def test_403_without_an_identity_predicate_is_not_a_role_rule(self):
        source = 'from fastapi import FastAPI, HTTPException\napp=FastAPI()\n@app.get("/api/limit")\ndef check(width:int):\n    if width >= 16:\n        raise HTTPException(403)\n    return {"width":width}\n'
        (self.root / "main.py").write_text(source)
        g = scan_repository(self.root, role="fullstack")
        g["source_id"] = 7
        report = build_cross_verification([g])
        drafts, _ = synthesize_requirements(cluster_modules([g],report),[g],{7:self.root},include_unconfirmed=True)
        row, = (d for d in drafts if d.get("rule",{}).get("http_status") == 403)
        self.assertIn("输入边界",row["title"])
        self.assertIn("width >= 16",row["acceptance_criteria"])
        self.assertIn("15、16、17",row["acceptance_criteria"])
        self.assertNotIn("403",row["acceptance_criteria"])
        self.assertNotIn("角色",row["acceptance_criteria"])
        self.assertEqual({e["line_number"] for e in row["evidences"]},{5,6})

    def test_rejection_does_not_invent_permissions_or_persistence(self):
        for expr in ("seal == 'broken'", "document.phase == 'proof'", "tab == 'role'"):
            label, question, procedure = condition_checks(dict(kind="guard",condition=expr,http_status=403))
            self.assertEqual(label,"条件分支")
            self.assertIn(expr,question)
            self.assertNotIn("角色",procedure)
        label, _, _ = condition_checks(dict(kind="guard",condition="user.role != 'editor'",http_status=403))
        self.assertEqual(label,"访问条件")
        _, _, state_check = condition_checks(dict(kind="state",condition="batch.ready",field="stage",value="sealed"))
        self.assertIn("batch.ready",state_check)
        self.assertIn("stage",state_check)
        self.assertIn("返回值本身不能证明落库",state_check)

    def test_bare_route_stays_searchable_and_not_asserted_or_executed(self):
        mods=[dict(module="spool",endpoints=[dict(path="/opaque",method="ANY",be_methods=["ANY"],status="incomplete")])]
        drafts,_ = synthesize_requirements(mods,[],{},include_unconfirmed=True)
        item, = drafts
        self.assertEqual(item["semantic_kind"],"technical_lead")
        self.assertTrue(item["open_questions"])
        self.assertIn("不回放请求", item["acceptance_criteria"])
        doc = assemble_prd_markdown("x",[],"",[],{},mods,drafts,{},[],include_unconfirmed=True)
        self.assertIn("技术线索 1 条，不等于业务功能",doc)
        self.assertIn("方法未定 /opaque",doc)
