"""Protocol and provenance tests, never invoke a live model."""
import copy
import json
from django.test import SimpleTestCase
from unittest.mock import patch

from apps.requirements_mgmt.semantic_discovery import generate_semantic_candidates


def fact(key,path="/api/books",**kw):
    return dict(id=key,kind="源码分支",scope="source",run_id=7,version="v-"+key,source_id=1,
                source_version="rev",file_version="file"+key,file_path="private/catalog.py",line_number=8,
                method="POST",path=path,detail="原始代码、私人文字和 secret=never_send",
                rule=dict(kind="guard",condition="not request.POST.get('title')",http_status=400),
                links=[],**kw)


def base(path="/api/books"):
    return {"origin_key":"original:"+path,"module":"catalog","target_ref":path,"methods":["POST"],
            "cross_status":"backend_only","title":"不得外发原始草案","content":"customer private raw details",
            "semantic_kind":"behavior_candidate","evidences":[]}


def provider(system,payload,**kwargs):
    rows=json.loads(payload)
    if "proposal" in rows[0]:
        return [dict(id=r["proposal"]["id"],decision="retain_hypothesis",refs=r["proposal"]["refs"],
                     challenge=r["allowed_challenge"],hypothesis=r["proposal"]["hypothesis"]) for r in rows]
    return [dict(scope=r["scope"],dimension="validation",subject="title",refs=[r["facts"][0]["ref"]],
                 hypothesis="当 title 未提供时，页面是否应显示对应输入反馈？") for r in rows]


class SemanticDiscoveryTests(SimpleTestCase):
    def mine(self,drafts,index,**options):
        return generate_semantic_candidates(drafts,index,enabled=True,allow_fact_transfer=True,**options)

    def test_explicit_separate_opt_in_and_no_configuration(self):
        rows=[base()];idx={"run_id":7,"facts":[fact("a")]}
        with patch("apps.requirements_mgmt.semantic_discovery._configured_chat") as configured:
            for flags in ({},{"enabled":True},{"allow_fact_transfer":True},{"enabled":"true","allow_fact_transfer":True}):
                got=generate_semantic_candidates(rows,idx,**flags)
                self.assertEqual(got["status"],"disabled")
                self.assertIn("未发送",got["message"])
            configured.assert_not_called()
        with patch("apps.requirements_mgmt.semantic_discovery._configured_chat",return_value=None):
            self.assertEqual(self.mine(rows,idx)["status"],"no_configuration")
        self.assertEqual(len(rows),1)

    def test_two_stages_produce_only_grounded_unconfirmed_draft_and_local_refs(self):
        drafts=[base()]
        first=copy.deepcopy(drafts)
        idx={"run_id":7,"facts":[fact("exact-fact")]}
        prompts=[]
        def fake(system,payload,**kwargs):
            prompts.append(payload)
            return provider(system,payload,**kwargs)
        stats=self.mine(drafts,idx,chat=fake)
        self.assertEqual(stats["status"],"complete")
        self.assertEqual(stats["calls"],2)
        self.assertEqual(stats["retained"],1)
        self.assertEqual(drafts[:1],first)
        for payload in prompts:
            for raw in ("private/catalog.py","exact-fact","/api/books","source_id","rev","原始代码","secret=never_send","customer private"):
                self.assertNotIn(raw,payload)
        self.assertIn("title",prompts[0])
        self.assertIn("observed_response_status",prompts[0])
        d=drafts[-1]
        self.assertEqual((d["semantic_kind"],d["intent_status"],d["review_state"]),("technical_lead","unconfirmed","unknown"))
        self.assertFalse(d["evidence_assessment"]["business_verified"])
        self.assertEqual(d["model_semantics"]["facts"],[{"fact_id":"exact-fact","fact_version":"v-exact-fact","relation":"model_hypothesis_basis"}])
        self.assertEqual(d["fact_ids"],["exact-fact"])
        self.assertFalse(d["direct_fact_ids"])
        self.assertIn("独立确认",d["acceptance_criteria"])
        self.assertNotIn("400",d["acceptance_criteria"])
        self.assertIn("title 未提供",d["model_semantics"]["hypothesis"])
        self.assertIn("title 未提供",d["content"])
        self.assertNotIn("title 未提供",d["acceptance_criteria"])
        self.assertIn(d["origin_key"],idx["facts"][0]["links"])
        again=self.mine(drafts,idx,chat=fake)
        self.assertEqual(again["retained"],0)
        self.assertEqual(again["duplicates"],1)
        self.assertEqual(len(drafts),2)

    def test_no_cross_scope_or_invented_fields_status_or_free_text(self):
        for malicious in (
            dict(scope="g0",dimension="validation",subject="title",refs=["g1f0"],hypothesis="当 title 未提供时，页面是否显示输入反馈？"),
            dict(scope="g0",dimension="persistence",subject="title",refs=["g0f0"],hypothesis="当 title 未提供时，页面是否显示输入反馈？"),
            dict(scope="g0",dimension="validation",subject="invented",refs=["g0f0"],hypothesis="当 title 未提供时，页面是否显示输入反馈？"),
            dict(scope="g0",dimension="validation",subject="title",refs=["g0f0"],hypothesis="当 title 未提供时，页面是否显示输入反馈？",acceptance_criteria="200 is passed"),
            dict(scope="g0",dimension="validation",subject="title",refs=["fake-fact"],hypothesis="当 title 未提供时，页面是否显示输入反馈？"),
        ):
            rows=[base("/a"),base("/b")]; idx={"run_id":7,"facts":[fact("a","/a"),fact("b","/b")]}
            def hostile(system,payload,**kwargs):
                return [malicious]
            got=self.mine(rows,idx,chat=hostile)
            self.assertEqual(got["retained"],0)
            self.assertGreater(got["rejected"],0)
            self.assertEqual(len(rows),2)

    def test_free_hypothesis_is_question_with_allowed_symbols_and_no_values(self):
        for text in ("是否管理员可以跳过 title 规则？","是否已验证 title 输出正确？",
                     "是否需要等待 300 秒再输入 title？","是否调用 unknownName 完成 title？",
                     "是否从 https://example.com 输入 title？","是否将 title 改成<abc>？",
                     "是否需要输入密码或凭据来完成 title？","是否需要重复输入十次 title？",
                     "title 必须已经验证并通过全部验收。"):
            rows=[base()];idx={"run_id":7,"facts":[fact("a")]}
            def hostile(system,payload,**kwargs):
                out=provider(system,payload,**kwargs)
                out[0]["hypothesis"]=text
                return out
            self.assertEqual(self.mine(rows,idx,chat=hostile)["retained"],0)

    def test_reviewer_cannot_rewrite_or_promote_hypothesis(self):
        for override in ({"refs":["other"]},{"decision":"approved"},{"challenge":"new_rule"},{"verified":True},{"hypothesis":"是否已经验收通过？"}):
            rows=[base()];idx={"run_id":7,"facts":[fact("a")]}
            def hostile(system,payload,**kwargs):
                result=provider(system,payload,**kwargs)
                if "proposal" in json.loads(payload)[0]:
                    result[0].update(override)
                return result
            self.assertEqual(self.mine(rows,idx,chat=hostile)["retained"],0)
            self.assertEqual(len(rows),1)

    def test_transport_failure_preserves_already_completed_batch(self):
        rows=[base(f"/api/group{i}") for i in range(5)]
        idx={"run_id":7,"facts":[fact(str(i),f"/api/group{i}") for i in range(5)]}
        calls=0
        def flaky(system,payload,**kwargs):
            nonlocal calls
            calls+=1
            if calls==3:
                raise RuntimeError("key should not be disclosed")
            return provider(system,payload,**kwargs)
        result=self.mine(rows,idx,chat=flaky)
        self.assertEqual(result["status"],"partial_provider_failure")
        self.assertEqual(result["retained"],3)
        self.assertEqual(len(rows),8)
        self.assertNotIn("key should",result["message"])

    def test_budget_visible_and_no_unlocated_or_old_run_facts(self):
        rows=[base(f"/api/group{i}") for i in range(4)]
        f=[fact(str(i),f"/api/group{i}") for i in range(4)]
        f.extend([dict(fact("stale","/api/group0"),run_id=6),dict(fact("no-file","/api/group0"),file_version="")])
        idx={"run_id":7,"facts":f}
        stats=self.mine(rows,idx,chat=provider,max_batches=1)
        self.assertEqual((stats["eligible_groups"],stats["processed_groups"],stats["unprocessed_groups"]),(4,3,1))
        self.assertEqual(stats["status"],"budget_limited")
        self.assertNotIn("stale",str([r.get("fact_ids") for r in rows]))
        self.assertNotIn("no-file",str([r.get("fact_ids") for r in rows]))

    def test_cursor_continues_oversized_scope_and_rejects_changed_snapshot(self):
        rows=[base("/inventory")]
        idx={"run_id":7,"facts":[fact(str(i),"/inventory") for i in range(28)]}
        a=self.mine(rows,idx,chat=provider,max_batches=1)
        self.assertEqual(a["eligible_operation_scopes"],1)
        self.assertEqual(a["eligible_groups"],4)
        self.assertEqual(a["unprocessed_groups"],1)
        self.assertEqual(a["facts_deferred"],4)
        self.assertIsNotNone(a["next_cursor"])
        b=self.mine(rows,idx,chat=provider,max_batches=1,cursor=a["next_cursor"])
        self.assertEqual(b["unprocessed_groups"],0)
        self.assertEqual(b["total_processed_groups"],4)
        self.assertEqual(b["status"],"complete")
        self.assertIsNone(b["next_cursor"])
        idx["facts"][0]["version"]="different"
        with patch("apps.requirements_mgmt.semantic_discovery._call") as call:
            c=self.mine(rows,idx,chat=provider,cursor=a["next_cursor"])
            self.assertEqual(c["status"],"invalid_cursor")
            call.assert_not_called()

    def test_no_sensitive_strings_or_runtime_values_in_projection(self):
        rows=[base()]
        root=fact("private")
        root["rule"]={"kind":"guard","condition":"api_token == 'customer-credential'","http_status":403}
        idx={"run_id":7,"facts":[root]}
        seen=[]
        def empty(system,payload,**kwargs):
            seen.append(payload)
            return []
        self.mine(rows,idx,chat=empty)
        self.assertTrue(seen)
        self.assertNotIn("token",seen[0]);self.assertNotIn("credential",seen[0])
        # Runtime transition without an explicitly corresponding local request is not sent.
        idx={"run_id":7,"facts":[dict(id="r",kind="状态观察",scope="runtime",run_id=7,version="r",
                method="POST",path="/api/books",action_id="a",request_id="r",action_kind="click",
                action_label="my customer email",from_sig="p",to_sig="q",state_change="changed",assertion_result="not_checked")]}
        seen.clear()
        self.mine(rows,idx,chat=empty)
        self.assertFalse(seen)
