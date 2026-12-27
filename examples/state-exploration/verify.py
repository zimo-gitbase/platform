"""Cross-check a saved demo without a database, browser, service or model."""
import argparse
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from apps.flow_lab.exploration import checks, graph


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def require(ok, message):
    if not ok:
        raise ValueError(message)


def verify(folder):
    result = read(folder / "acceptance.json")
    library = read(folder / "library.json")
    orders = read(folder / "orders.json")
    for item, adapter, count in [(library, "walk-library", result["expanded"]),
                                 (orders, "walk-orders", result["orders"])]:
        require(item["adapter"] == adapter and item["version"] == checks.version(adapter), "适配器版本不匹配")
        require(len(item["traces"]) == count, "导出路径数不匹配")
        require(graph.graph(item["traces"]) == item["graph"], "从轨迹重算的状态地图有差异")
        for trace in item["traces"]:
            for step in trace["steps"]:
                require(step["controls"].count(step["action"]) == 1 and step["action"] not in step["disabled"],
                        "步骤无法对应到唯一可用控件")
                require(step["requests"][0]["http"] == step["api"]["http"], "请求与响应记录不匹配")
        print(f"{adapter} · {count} 条路径，{len(item['graph']['nodes'])} 个状态")

    point = result["decision"]
    trace, = [t for t in library["traces"] if t["point"] == point["id"]]
    require(point["study_id"] == library["id"] and point["assessment"]["classification"] == "conflict",
            "未找到原始冲突")
    require(point["decision"]["resolution"] and point["published_at"], "会审未完成")
    decision = read(HERE / "decision.json")
    rules = [{"step":i, "field":field, "expected":value} for i,field,value in decision["rules"]]
    require(point["decision"]["path_rules"] == rules, "会审断言与独立决定不同")
    actions = [s["action"] for s in trace["steps"]]
    for key, status, build in (("failure_run", "failed", "lab://observed"),
                               ("corrected_run", "passed", "lab://corrected")):
        row, = result[key]["details"]
        cell = row["flow"]
        require(row["testcase_id"] == point["testcase_id"] and cell["scenario"] == trace["key"]
                and cell["build"] == build and cell["adapter"] == library["adapter"]
                and cell["version"] == library["version"] and cell["rules"] == rules
                and cell["decision_ref"] == point["decision"]["decision_ref"], "执行与会审版本不匹配")
        require([s["action"] for s in cell["steps"]] == actions == cell["actions"], "重放步骤与采集不同")
        differences = []
        for rule in rules:
            layer, field = rule["field"].split(".")
            value = cell["steps"][rule["step"] - 1][layer][field]
            if type(value) is not type(rule["expected"]) or value != rule["expected"]:
                differences.append({**rule, "actual":value, "missing":False})
        require(cell["differences"] == differences and bool(differences) == (status == "failed")
                and row["status"] == status and result[key][status] == 1, "实测值与执行结论不匹配")
        if differences:
            require(row["defect"]["created"] and result["defects"] == 1, "失败未关联缺陷")
        print(f"{build} · {len(rules)} 条断言，{len(differences)} 项差异", *(d["field"] for d in differences))

    snapshot = result["rebuilt_plan"]["snapshot"]
    require(snapshot["journey"] == point["study_id"] and
            snapshot["cases"][0]["testcase_id"] == point["testcase_id"], "重建计划丢失原路径")
    require(result["formal"] == dict(total=2, failed=1, passed=1, skipped=0, pass_rate=0.5)
            and not result["page_errors"], "正式执行统计或页面错误有变化")
    require(graph.graph(read(HERE / "document-traces.json")["traces"]) == result["offline_import"],
            "文稿轨迹与导入分析不匹配")
    gap = result["hypothesis"]
    require(gap["assessment"]["classification"] == "hypothesis" and not gap["assessment"]["facts"]
            and not gap["testcase_id"] and not gap["plan_id"], "未验证假设被当作运行事实或生成了用例")
    print("离线核对通过。以上是保存记录的一致性检查，未启动新执行。")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("folder", nargs="?", type=Path, default=ROOT / "docs/state-exploration/sample")
    verify(cli.parse_args().folder)
