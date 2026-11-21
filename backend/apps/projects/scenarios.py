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


# ---------------------------------------------------------------------------
# 资源 ID 占位符替换
# ---------------------------------------------------------------------------

_NUMERIC_ID_RE = re.compile(r"/(\d+)(?=/|$)")


def _resource_name_from_path(path: str, pos: int) -> str:
    """从路径中数字 ID 前面的段猜资源名，如 /api/songs/123/ → song。"""
    segment = path[:pos].rstrip("/").rsplit("/", 1)[-1]
    # 去掉复数 s，简单规则
    name = segment.rstrip("s") if segment.endswith("s") and len(segment) > 1 else segment
    return name or "resource"


def replace_resource_ids(request_chain: list) -> tuple[list, list]:
    """扫描 request_chain 中每个 step 的 url/path，将硬编码数字 ID 替换为占位符。

    Returns:
        (updated_chain, setup_steps) — updated_chain 是替换后的副本，
        setup_steps 是需要插到 chain 头部的 create_resource 步骤列表。
    """
    updated_chain: list[dict] = []
    setup_map: dict[str, dict] = {}  # store_as -> setup step，去重

    for step in request_chain:
        step = dict(step)
        for key in ("url", "path"):
            raw = step.get(key)
            if not raw:
                continue
            value = str(raw)
            offset = 0
            new_value = value
            for m in _NUMERIC_ID_RE.finditer(value):
                resource = _resource_name_from_path(value[: m.start() + offset], m.start() + offset)
                placeholder = f"{resource}_id"
                # 替换 /123 → /{resource_id}
                old = m.group(0)          # e.g. "/123"
                new = f"/{{{placeholder}}}"
                new_value = new_value.replace(old, new, 1)
                offset += len(new) - len(old)
                if placeholder not in setup_map:
                    setup_map[placeholder] = {
                        "action": "create_resource",
                        "resource": resource,
                        "store_as": placeholder,
                    }
            step[key] = new_value
        updated_chain.append(step)

    setup_steps = list(setup_map.values())
    return updated_chain, setup_steps


# ---------------------------------------------------------------------------
# 内部：从 flow 构建 steps / chain（含无 API 时的 manual 步骤）
# ---------------------------------------------------------------------------

def _flow_steps(flow: dict) -> tuple[list[dict], list[dict], bool]:
    """返回 (steps, chain, incomplete)。

    incomplete=True 表示有 transition 没有对应接口，使用了 manual driver。
    """
    steps = [{"action": "准备前置数据：确认测试账号与依赖数据可用",
              "expected": "前置条件满足，环境可用"}]
    chain: list[dict] = []
    incomplete = False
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
        if api:
            steps.append({"action": f"{action}（{api['method']} {api['path']}）",
                          "expected": f"状态变为：{target}"})
            chain.append({**api, "note": action})
        else:
            # 无对应接口 → 生成 manual 驱动步骤
            transition_name = action
            step = {
                "action": f"手动触发状态变更: {transition_name}",
                "driver": "manual",
                "note": "未发现对应接口，需人工或桩件模拟",
            }
            steps.append({"action": step["action"], "expected": f"状态变为：{target}"})
            chain.append(step)
            incomplete = True
    for extra in apis[1:4]:
        parsed = _parse_api(extra)
        if any(c.get("method") == parsed["method"] and c.get("path") == parsed["path"]
               for c in chain):
            continue
        steps.append({"action": f"补充验证 {parsed['method']} {parsed['path']}",
                      "expected": "返回符合契约，数据一致"})
        chain.append({**parsed, "note": "补充"})
    steps.append({"action": "校验最终状态与关联数据", "expected": "与业务流模型一致，无孤儿数据"})
    return steps, chain, incomplete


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
        steps, chain, incomplete = _flow_steps(flow)
        if not chain:
            skipped.append({"flow": flow["name"],
                            "reason": "业务流没有可执行接口（仅实体推断），不生成空壳用例"})
            continue
        if len(steps) < 3:
            skipped.append({"flow": flow["name"], "reason": "业务流信息不足，未生成"})
            continue

        # 资源 ID 占位符替换，setup_steps 插到 chain 头部
        chain, setup_steps = replace_resource_ids(chain)
        if setup_steps:
            chain = setup_steps + chain

        test_data: dict = {
            "flow": flow,
            "request_chain": chain,
            "knowledge_refs": ["business_flows", "entity_graph", "apis"],
        }
        if incomplete:
            test_data["request_chain_incomplete"] = True

        case = TestCase.objects.create(
            project=project, code=_next_code(project), title=title, kind="api",
            maintainer=user, current_version=1, status="draft", priority="P1",
            origin="rule", tags=["scenario", "platform:api"])
        TestCaseVersion.objects.create(
            testcase=case, version_no=1, steps=steps,
            test_data=test_data,
            source="rule",
            change_note=f"由业务流「{flow['name']}」自动生成的高阶场景", created_by=user)
        created.append({"id": case.id, "code": case.code, "title": title,
                        "steps": len(steps), "chain": len(chain)})
    return {"created": created, "skipped": skipped, "source": record.source,
            "flows": len(flows), "note": source_note}
