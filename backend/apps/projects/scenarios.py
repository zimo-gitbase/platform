"""流程级组合 / 高阶场景自动生成。

输入：业务流模型（实体关系 + 状态语义 + 接口推导，可 AI 深化）。
输出：多步骤、跨接口的"高阶场景"用例，带 request_chain 供执行器/人工复现。

规则版只使用知识库里真实存在的接口与状态，不编造路径；场景去重按标题。
"""
from __future__ import annotations

import re


def _parse_api(text: str) -> dict:
    m = re.match(r"^\s*([A-Za-z]+)\s+(\S+)\s*$", str(text or ""))
    return {"method": m.group(1).upper(), "path": m.group(2)} if m else {}


def _flow_steps(flow: dict) -> tuple[list[dict], list[dict]]:
    steps = [{"action": "准备前置数据：确认测试账号与依赖数据可用",
              "expected": "前置条件满足，环境可用"}]
    chain: list[dict] = []
    apis = [a for a in (flow.get("apis") or []) if _parse_api(a)]
    transitions = [t for t in (flow.get("transitions") or []) if isinstance(t, dict)]
    if apis:
        first = _parse_api(apis[0])
        steps.append({"action": f"调用入口接口 {first['method']} {first['path']}",
                      "expected": "返回成功（2xx），建立初始状态"})
        chain.append({**first, "note": "入口"})
    for t in transitions[:6]:
        api = _parse_api(t.get("api"))
        action = str(t.get("action") or "执行状态变更")
        target = str(t.get("to") or "目标状态")
        steps.append({"action": f"{action}（{api['method']} {api['path']}）" if api else action,
                      "expected": f"状态变为：{target}"})
        if api:
            chain.append({**api, "note": action})
    for extra in apis[1:4]:
        parsed = _parse_api(extra)
        if any(c["method"] == parsed["method"] and c["path"] == parsed["path"] for c in chain):
            continue
        steps.append({"action": f"补充验证 {parsed['method']} {parsed['path']}",
                      "expected": "返回符合契约，数据一致"})
        chain.append({**parsed, "note": "补充"})
    steps.append({"action": "校验最终状态与关联数据", "expected": "与业务流模型一致，无孤儿数据"})
    return steps, chain


def generate_scenarios(project, *, user=None, use_llm: bool = False, limit: int = 12) -> dict:
    from apps.testcases.models import TestCase, TestCaseVersion
    from apps.testcases.services import _next_code
    from .models import BusinessFlow
    from .flows import generate_flows

    record = BusinessFlow.objects.filter(project=project).order_by("-id").first()
    source_note = ""
    if record is None:
        out = generate_flows(project, use_llm=use_llm)
        record = BusinessFlow.objects.get(id=out["id"])
        source_note = f"首次生成业务流（{out['source']}）"
    flows = [f for f in (record.flows or []) if isinstance(f, dict) and f.get("name")]
    created, skipped = [], []
    for flow in flows[:limit]:
        title = f"高阶场景：{flow['name']}"[:300]
        if TestCase.objects.filter(project=project, title=title).exists():
            skipped.append({"flow": flow["name"], "reason": "已存在同名场景"})
            continue
        steps, chain = _flow_steps(flow)
        if not chain:
            skipped.append({"flow": flow["name"],
                            "reason": "业务流没有可执行接口（仅实体推断），不生成空壳用例"})
            continue
        if len(steps) < 3:
            skipped.append({"flow": flow["name"], "reason": "业务流信息不足，未生成"})
            continue
        case = TestCase.objects.create(
            project=project, code=_next_code(project), title=title, kind="api",
            maintainer=user, current_version=1, status="draft", priority="P1",
            origin="rule", tags=["scenario", "platform:api"])
        TestCaseVersion.objects.create(
            testcase=case, version_no=1, steps=steps,
            test_data={"flow": flow, "request_chain": chain,
                       "knowledge_refs": ["business_flows", "entity_graph", "apis"]},
            source="rule",
            change_note=f"由业务流「{flow['name']}」自动生成的高阶场景", created_by=user)
        created.append({"id": case.id, "code": case.code, "title": title,
                        "steps": len(steps), "chain": len(chain)})
    return {"created": created, "skipped": skipped, "source": record.source,
            "flows": len(flows), "note": source_note}
