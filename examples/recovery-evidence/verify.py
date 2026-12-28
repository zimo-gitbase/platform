"""Cross-check the exported observations and both runs without starting Django or a browser."""
import argparse
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0,str(ROOT/"backend"))
from apps.flow_lab import journeys, oracle
from apps.flow_lab.recovery import driver, windows


def read(file):
    return json.loads(file.read_text(encoding="utf-8"))


def require(test, reason):
    if not test:
        raise ValueError(reason)


def verify(folder):
    study = read(folder/"timeline.json")
    result = read(folder/"acceptance.json")
    decision = read(HERE/"decision.json")
    rules = [dict(step=i,field=f,expected=v) for i,f,v in decision["rules"]]
    traces = study["traces"]
    require(study["adapter"]==driver.ADAPTER and study["version"]==journeys.version(driver.ADAPTER),
            "适配器版本已变化，请重新采集")
    require([t["key"] for t in traces]==list(driver.SCHEDULES), "采集场景不完整")
    for t in traces:
        require(driver.valid_evidence(t["key"],t["steps"]), "并发或连续读数无法复核")
    window, = study["timeline"]["history"]
    spec = {"field":"db.refunded","expected":rules[0]["expected"],"by":3,"through":4}
    require(windows.compare(traces,spec)==window, "窗口结果与采集读数不符")
    require([r["status"] for r in window["rows"]]==["relapse","stable","late","absent"],
            "四种投递情况与记录不符")
    print("已核对 4 组并发请求、16 个检查点、投递日志和退款流水。")
    review = result["decision"]
    trace = traces[0]
    require(trace["point"]==review["id"] and review["study_id"]==study["id"] and review["published_at"]
            and review["assessment"]==trace["assessment"] and review["assessment"]["classification"]=="conflict"
            and review["requirement_id"] and review["plan_id"] and review["decision"]["path_rules"]==rules
            and review["decision"]["resolution"]==decision["冲突处理依据"]
            and review["decision"]["decision_ref"]==decision["独立判定依据"], "复核、冲突或规则未关联")
    for run, build, status in (("failure_run","lab://observed","failed"),("corrected_run","lab://corrected","passed")):
        item, = result[run]["details"]
        cell = item["flow"]
        require(cell["adapter"]==driver.ADAPTER and cell["version"]==study["version"]
                and cell["scenario"]==trace["key"] and cell["build"]==build
                and item["testcase_id"]==review["testcase_id"] and cell["rules"]==rules
                and cell["decision_ref"]==decision["独立判定依据"]
                and cell["actions"]==[s["action"] for s in trace["steps"]]
                and driver.valid_evidence(cell["scenario"], cell["steps"],build=="lab://corrected"), "用例、版本或路径证据有误")
        differences = []
        for rule in rules:
            layer, key = rule["field"].split(".")
            actual = cell["steps"][rule["step"]-1][layer][key]
            if type(actual)!=type(rule["expected"]) or actual!=rule["expected"]:
                differences.append({**rule,"actual":actual,"missing":False})
        expected = [(4,"db.refunded",8400),(4,"db.refunds",2),(4,"db.net",-4200)] if status=="failed" else []
        require([(d["step"],d["field"],d["actual"]) for d in differences]==expected
                and differences==cell["differences"] and item["status"]==status and result[run][status]==1
                and cell["summary"]=="\n".join(oracle.describe(d) for d in differences), "执行差异有误")
        if differences:
            require(item["defect"]["created"] and item["attribution"]["source"]=="reviewed_flow", "缺陷未关联")
        else:
            require("defect" not in item and cell["steps"][-1]["log"]["结果"]=="去重已确认", "修正版未完成去重")
        print(build, len(rules), "项断言，差异", len(differences))
    pending = read(folder/"pending.json")
    condition = dict(field="db.refund_cents",other="reload.receipt_cents",by=3,through=4)
    expected_window = windows.compare(pending["traces"],condition)
    row, = expected_window["rows"]
    require(pending["adapter"]=="walk-tickets" and pending["version"]==journeys.version("walk-tickets")
            and pending["timeline"]["history"]==[expected_window] and row["status"]=="unknown"
            and [s["match"] for s in row["samples"]]==[None, False]
            and "回执丢失" in row["samples"][0]["reason"], "原票务路径的中间回执被误判")
    rows = read(HERE/"warehouse.json")["traces"]
    pair = dict(field="db.累计出库",other="api.累计出库",by=2,through=3)
    require(windows.compare(rows,pair)==result["offline"]
            and [r["status"] for r in result["offline"]["rows"]]==["relapse","stable","unknown","unknown"],
            "脱敏记录对照有误")
    require(result["formal"]==dict(total=2,passed=1,failed=1,skipped=0,pass_rate=0.5)
            and result["defects"]==1 and result["page_errors"]==[]
            and result["questions"]["source"]=="rule", "执行报告或离线问题来源有误")
    print("复核、缺陷、报告和离线导入一致。仅核对存档，未重新执行被测应用。")


if __name__=="__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder",type=Path,nargs="?",default=ROOT/"docs/recovery-evidence/sample")
    verify(parser.parse_args().folder)
