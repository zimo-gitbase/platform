"""Breadth-first search. Persist only witnessed paths. Never join two partial paths."""
from collections import deque
import json
import time

from .. import probe
from .browser import ADAPTERS, branch, NotReproducible


def identity(role, state):
    return json.dumps([role, state["ui"], state["db"], sorted(state["controls"]), sorted(state["disabled"])],
                      ensure_ascii=False, sort_keys=True)


def after(step):
    return {"ui":step["ui"], "db":step["db"], "controls":step["next_controls"], "disabled":step["next_disabled"]}


def validate_budget(depth, limit):
    if type(depth) is not int or not 1 <= depth <= 6 or type(limit) is not int or not 1 <= limit <= 24:
        raise ValueError("探索深度为 1 到 6 步，路径上限为 1 到 24 条")


def walk(roles, open_branch, depth, limit, seconds=150):
    validate_budget(depth, limit)
    queue, visited, traces, gaps = deque(), set(), [], []
    start = time.monotonic()

    def gap(role, prefix, name, reason):
        gaps.append({"role": role, "path": list(prefix), "action": name, "reason": reason})

    def enqueue(role, prefix, state):
        node = identity(role, state)
        if node in visited:
            return
        visited.add(node)
        for name in state["disabled"]:
            gap(role, prefix, name, "控件禁用")
        for name in dict.fromkeys(state["controls"]):
            if state["controls"].count(name) != 1 or name in state["disabled"]:
                gap(role, prefix, name, "同名控件")
            elif len(prefix) >= depth:
                gap(role, prefix, name, "深度上限")
            else:
                queue.append((role, prefix, node, name))

    roots = {}
    for role in roles:
        with open_branch(role) as page:
            roots[role] = page.observe()
            enqueue(role, (), roots[role])
    attempted = 0
    while queue and attempted < limit and time.monotonic() - start < seconds:
        role, prefix, source, name = queue.popleft()
        attempted += 1
        try:
            with open_branch(role) as page:
                steps = [page.click(action) for action in prefix]
                if identity(role, page.observe()) != source:
                    raise NotReproducible("重新进入后的前置状态不一致")
                step = page.click(name, reload=True)
        except NotReproducible as exc:
            gap(role, prefix, name, str(exc))
            continue
        steps.append(step)
        traces.append({"key": f"path-{attempted}", "title": f"{probe.ROLES.get(role,role)} · "
                       + " → ".join((*prefix, name)), "steps": steps})
        enqueue(role, (*prefix, name), after(step))
    for role, prefix, _, name in queue:
        gap(role, prefix, name, "路径上限" if attempted >= limit else "时间上限")
    if not traces:
        raise probe.Unavailable("没有完成可复查的操作，未生成需求点")
    return traces, {"depth": depth, "limit": limit, "attempted": attempted, "states": len(visited),
                    "roles": list(roles), "gaps": gaps, "roots": roots}


def explore(adapter, depth, limit):
    if not isinstance(adapter, str) or adapter not in ADAPTERS:
        raise ValueError("请选择已注册的隔离应用")
    validate_budget(depth, limit)
    _, roles, factory = ADAPTERS[adapter]
    with probe.chromium() as browser:
        return walk(roles, lambda role: branch(browser, factory, role), depth, limit)


def extend(study, index):
    """Follow one recorded open branch. Never accept free-form actions from the client."""
    from copy import deepcopy
    meta = deepcopy(study.exploration)
    if (study.adapter not in ADAPTERS or type(index) is not int or
            not 0 <= index < len(meta["gaps"]) or len(study.traces) >= 32):
        raise ValueError("路径编号无效或已达本组 32 条上限")
    gap = meta["gaps"].pop(index)
    role, prefix, name = gap["role"], gap["path"], gap["action"]
    if gap["reason"] not in ("路径上限", "深度上限", "时间上限") or len(prefix) >= 6:
        raise ValueError("该操作不可继续探索")
    nodes = {(r, ()): state for r,state in meta["roots"].items()}
    for t in study.traces:
        steps = t["steps"]
        nodes[(steps[-1]["role"], tuple(s["action"] for s in steps))] = after(steps[-1])
    state = nodes[(role, tuple(prefix))]
    with probe.chromium() as browser, branch(browser, ADAPTERS[study.adapter][2], role) as page:
        steps = [page.click(action) for action in prefix]
        if identity(role, page.observe()) != identity(role, state):
            raise NotReproducible("前置状态已经变化，保留原记录，请重新探索")
        steps.append(page.click(name, reload=True))
    new = after(steps[-1])
    if identity(role, new) not in {identity(r, node) for (r,_),node in nodes.items()}:
        meta["states"] += 1
        for label in dict.fromkeys(new["controls"] + new["disabled"]):
            reason = "深度上限" if len(steps) >= meta["depth"] else "路径上限"
            if label in new["disabled"]:
                reason = "控件禁用"
            if new["controls"].count(label) > 1:
                reason = "同名控件"
            meta["gaps"].append({"role":role,"path":prefix + [name],"action":label,"reason":reason})
    meta["attempted"] += 1
    return {"key": f"path-{meta['attempted']}", "title": f"{probe.ROLES.get(role,role)} · "
            + " → ".join(prefix + [name]), "steps": steps}, meta
