"""只读工具层：助手/流程可调用的白名单工具，全部落审计。

工具只读，不创建/修改/执行；参数由服务端校验，project 强制隔离。
"""
from __future__ import annotations

TOOLS = {
    "risk_ranking": "按风险排序需求（先测什么）",
    "regression_pick": "按变更/P0/flaky 选择回归用例",
    "knowledge_search": "在项目知识库里检索",
    "entity_graph": "实体关系与状态候选",
    "release_decision": "基于证据给出发布判断（不落库）",
}


def _int_arg(args: dict, key: str, default: int, maximum: int | None = None) -> int:
    try:
        value = int(args.get(key) or default)
    except (TypeError, ValueError):
        raise ValueError(f"{key} 必须是整数")
    if maximum is not None:
        value = min(value, maximum)
    return value


def call_tool(project, name: str, args: dict | None = None) -> dict:
    if args is not None and not isinstance(args, dict):
        raise ValueError("args 必须是对象（dict）")
    args = args or {}
    if name not in TOOLS:
        raise ValueError(f"未知工具：{name}（可用：{'、'.join(TOOLS)}）")
    if name == "risk_ranking":
        from apps.projects.risk import rank
        return {"rows": rank(project, limit=_int_arg(args, "limit", 20, 100))}
    if name == "regression_pick":
        from apps.projects.regression import pick
        return pick(project, since_days=_int_arg(args, "since_days", 14),
                    requirement_ids=args.get("requirement_ids"),
                    limit=_int_arg(args, "limit", 40, 100))
    if name == "knowledge_search":
        from apps.projects import knowledge
        snap = knowledge.latest(project)
        if not snap:
            return {"hits": [], "note": "尚未构建知识库"}
        return {"hits": knowledge.search(snap, str(args.get("q") or ""))}
    if name == "entity_graph":
        from apps.projects import knowledge
        snap = knowledge.latest(project)
        if not snap:
            return {"entity_graph": {"nodes": [], "edges": []}, "state_candidates": []}
        sec = snap.sections or {}
        return {"entity_graph": sec.get("entity_graph") or {"nodes": [], "edges": []},
                "state_candidates": sec.get("state_candidates") or []}
    if name == "release_decision":
        from apps.projects.release import decide
        return decide(project, use_llm=False)
    raise ValueError("工具未实现")
