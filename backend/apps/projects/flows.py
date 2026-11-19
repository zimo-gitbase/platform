"""实体关系与业务流模型（阶段 2 设计器的地基）。

不靠大模型：从数据模型（表/字段）+ 已发现接口（路径资源）推导实体图，
外键命名约定（xxx_id）作为边；推导不出的关系留空，不臆造。
"""
from __future__ import annotations

import re


def _base(name: str) -> str:
    return str(name).split(".")[-1].lower()


def _singular(word: str) -> str:
    word = word.lower()
    if word.endswith("ies"):
        return word[:-3] + "y"
    if word.endswith("ses"):
        return word[:-2]
    if word.endswith("s") and not word.endswith("ss"):
        return word[:-1]
    return word


def build_entity_graph(tables: list[dict], apis: list[dict]) -> dict:
    by_base = {_base(t.get("name")): t.get("name") for t in tables}
    singular_map = {_singular(b): full for b, full in by_base.items()}
    nodes = []
    edges = []
    for table in tables:
        base = _base(table.get("name"))
        apis_for = sorted({
            f"{a.get('method')} {a.get('path')}" for a in apis
            if re.search(rf"(^|/){re.escape(base)}(/|$)", str(a.get("path", "")).lower())
            or re.search(rf"(^|/){re.escape(_singular(base))}(/|$)", str(a.get("path", "")).lower())
        })
        nodes.append({"table": table.get("name"), "columns": len(table.get("columns") or []),
                      "apis": apis_for})
        for col in table.get("columns") or []:
            cname = str(col.get("name", ""))
            if not cname.endswith("_id"):
                continue
            ref = cname[:-3]
            target = by_base.get(ref) or by_base.get(ref + "s") or singular_map.get(_singular(ref))
            if target and target != table.get("name"):
                edges.append({"from": table.get("name"), "to": target, "via": cname})
    return {"nodes": nodes, "edges": edges,
            "stats": {"tables": len(nodes), "edges": len(edges)}}


def state_like_requirements(requirements: list[dict]) -> list[dict]:
    """找出带状态语义的需求（绑定/解绑/切换/同步/删除等），作为状态机候选。"""
    words = ("绑定", "解绑", "切换", "同步", "登录", "退出", "删除", "恢复", "启用", "停用", "状态")
    out = []
    for r in requirements:
        title = str(r.get("title", ""))
        hits = [w for w in words if w in title]
        if hits:
            out.append({"code": r.get("code"), "title": title, "states": hits[:4]})
    return out[:80]


def _deterministic_flows(entity_graph: dict, state_candidates: list[dict]) -> list[dict]:
    flows = []
    edges = entity_graph.get("edges") or []
    nodes = {n["table"]: n for n in (entity_graph.get("nodes") or [])}
    for st in state_candidates[:10]:
        flows.append({
            "name": f"{st['code']} 状态流转",
            "entity": "",
            "states": st.get("states") or [],
            "transitions": [],
            "apis": [],
            "risks": [f"需求含状态语义：{'/'.join(st.get('states') or [])}"],
            "source": "rule",
        })
    for edge in edges[:20]:
        flows.append({
            "name": f"{edge['from']} → {edge['to']} 数据流转",
            "entity": edge["from"],
            "states": ["创建", "关联", "删除"],
            "transitions": [{"from": "不存在", "to": "已关联", "action": f"写入 {edge['from']}.{edge['via']}",
                             "api": (nodes.get(edge["from"], {}).get("apis") or [""])[0]}],
            "apis": (nodes.get(edge["from"], {}).get("apis") or [])[:4],
            "risks": ["外键关联可能产生孤儿数据"],
            "source": "rule",
        })
    return flows[:30]


def generate_flows(project, *, use_llm: bool = True) -> dict:
    """生成业务流：规则版保底，AI 版深化（失败自动回退）。"""
    from apps.core import llm
    from .models import ProjectKnowledge, BusinessFlow
    snap = ProjectKnowledge.objects.filter(project=project).first()
    sections = (snap.sections or {}) if snap else {}
    base = _deterministic_flows(sections.get("entity_graph") or {}, sections.get("state_candidates") or [])
    source, model = "rule", ""
    if use_llm and llm.configured():
        reqs = [{"code": r.get("code"), "title": r.get("title")}
                for r in (sections.get("requirements") or [])[:60]]
        tables = [{"name": t.get("name"), "columns": [c.get("name") for c in (t.get("columns") or [])[:8]]}
                  for t in (sections.get("data_model") or [])[:20]]
        apis = [{"method": a.get("method"), "path": a.get("path")} for a in (sections.get("apis") or [])[:30]]
        prompt = ("需求（编号+标题）：\n" + __import__("json").dumps(reqs, ensure_ascii=False) +
                  "\n数据表：\n" + __import__("json").dumps(tables, ensure_ascii=False) +
                  "\n接口：\n" + __import__("json").dumps(apis, ensure_ascii=False))
        data = llm.chat_json(
            "你是测试架构师。基于需求、数据表与接口，输出业务流/状态机模型 JSON："
            '{"flows":[{"name":"...","entity":"表名或对象","states":["..."],'
            '"transitions":[{"from":"...","to":"...","action":"...","api":"METHOD /path"}],'
            '"apis":["..."],"risks":["..."]}]}。'
            "只使用给出的表与接口，不臆造；最多 8 条流。", prompt, timeout=120)
        if isinstance(data, dict) and isinstance(data.get("flows"), list):
            ai_flows = [f for f in data["flows"] if isinstance(f, dict) and f.get("name")][:8]
            if ai_flows:
                for f in ai_flows:
                    f["source"] = "llm"
                base = ai_flows + [b for b in base if b.get("source") == "rule"][:6]
                source, model = "llm", llm.resolve_model() or ""
    record = BusinessFlow.objects.create(project=project, source=source, flows=base, model=model)
    return {"id": record.id, "source": source, "model": model, "flows": base}
