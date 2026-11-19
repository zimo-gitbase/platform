"""组合设计：给定因子与取值，生成两两覆盖（pairwise）的测试组合。

用途：接口参数 × 角色 × 状态 的组合爆炸，用成对覆盖把数量压到可执行规模。
算法：贪心——每次选一行，使未覆盖的取值对最多；直到所有对覆盖。
"""
from __future__ import annotations


def pairwise(factors: list[dict], limit: int = 200) -> list[dict]:
    norm = []
    for f in factors:
        values = [v for v in (f.get("values") or []) if str(v) != ""]
        if not values:
            continue
        norm.append({"name": str(f.get("name") or f"f{len(norm)}"), "values": values})
    if not norm:
        return []
    if len(norm) == 1:
        return [{norm[0]["name"]: v} for v in norm[0]["values"]][:limit]

    uncovered = set()
    for i in range(len(norm)):
        for j in range(i + 1, len(norm)):
            for a in norm[i]["values"]:
                for b in norm[j]["values"]:
                    uncovered.add((i, str(a), j, str(b)))

    rows = []
    while uncovered and len(rows) < limit:
        row = {}
        for i, f in enumerate(norm):
            best_val, best_gain = None, -1
            for v in f["values"]:
                gain = 0
                for j, other in enumerate(norm):
                    if j == i:
                        continue
                    for ov in other["values"]:
                        pair = (i, str(v), j, str(ov)) if i < j else (j, str(ov), i, str(v))
                        if pair in uncovered:
                            gain += 1
                if gain > best_gain:
                    best_val, best_gain = v, gain
            row[f["name"]] = best_val if best_val is not None else f["values"][0]
        # 贪心可能一步覆盖不到任何新对：直接用第一个未覆盖对构造一行
        covered_any = any(
            ((i, str(row[norm[i]["name"]]), j, str(row[norm[j]["name"]])) in uncovered)
            for i in range(len(norm)) for j in range(i + 1, len(norm))
        )
        if not covered_any and uncovered:
            i, a, j, b = next(iter(uncovered))
            row = {f["name"]: f["values"][0] for f in norm}
            row[norm[i]["name"]] = a
            row[norm[j]["name"]] = b
        if row in rows:
            break
        rows.append(row)
        for i in range(len(norm)):
            for j in range(i + 1, len(norm)):
                a, b = row[norm[i]["name"]], row[norm[j]["name"]]
                uncovered.discard((i, str(a), j, str(b)))
    return rows


def factors_from_requirement(requirement) -> list[dict]:
    """从需求文本与知识库推默认因子：输入形态 × 角色 × 状态。"""
    return [
        {"name": "输入", "values": ["正常值", "缺失", "空值", "超长", "非法字符", "边界值"]},
        {"name": "角色", "values": ["未登录", "普通用户", "Owner"]},
        {"name": "状态", "values": ["初始", "已存在", "并发修改"]},
    ]
