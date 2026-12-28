"""Recompute saved comparisons and outcomes. No service or browser is launched."""
import argparse
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0,str(ROOT/"backend"))
from apps.flow_lab import journeys
from apps.flow_lab.forms import compare


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def verify(folder):
    study = read(folder/"forms.json")
    result = read(folder/"acceptance.json")
    decision = read(HERE/"decision.json")
    traces = study["traces"]
    require(study["version"]==journeys.version(study["adapter"]), "适配器版本变化，请重新采集")
    require(len(traces)==21 and study["exploration"]["remaining"]==0, "计划未完成")
    blocked = study["exploration"]["blocked"]
    require(len(blocked)==3 and all(b["posts"]==0 and b["before"]==b["after"] for b in blocked),
            "浏览器校验记录有误")
    actual, = study["comparisons"]["history"]
    require(compare.compare(traces,actual["spec"])==actual, "比较无法从轨迹重算")
    require((len(actual["support"]),len(actual["counterexamples"]),actual["excluded"])==(16,2,3),
            "预约比较统计变化")
    counter = actual["counterexamples"][0]
    require((counter["control"]["control"],counter["control"]["counter"])==(4,5), "缺少相邻人数对照")
    trace, = [t for t in traces if t["key"]==counter["key"]]
    review = result["decision"]
    require(trace["point"]==review["id"] and review["study_id"]==study["id"]
            and review["assessment"]["classification"]=="conflict" and review["published_at"],
            "复核未关联原冲突")
    rules = [dict(step=i,field=f,expected=v) for i,f,v in decision["rules"]]
    require(review["decision"]["path_rules"]==rules and review["decision"]["resolution"],
            "会审依据与断言有差异")
    print("21 条路径，16 条相符，2 条反例，3 条取消被排除。另有 3 次浏览器拦截。")
    for run,build,status in (("failure_run","lab://observed","failed"),("corrected_run","lab://corrected","passed")):
        item, = result[run]["details"]
        cell = item["flow"]
        require(cell["scenario"]==trace["key"] and item["testcase_id"]==review["testcase_id"]
                and cell["adapter"]==study["adapter"] and cell["version"]==study["version"]
                and cell["build"]==build and cell["inputs"]==trace["steps"][0]["inputs"]
                and cell["actions"]==[s["action"] for s in trace["steps"]]==[s["action"] for s in cell["steps"]]
                and cell["decision_ref"]==decision["独立判定依据"] and cell["rules"]==rules
                and journeys.valid_form(cell), "执行与复核记录不符")
        differences=[]
        for rule in rules:
            group,field=rule["field"].split(".")
            value=cell["steps"][rule["step"]-1][group][field]
            if type(value)!=type(rule["expected"]) or value!=rule["expected"]:
                differences.append({**rule,"actual":value,"missing":False})
        require(differences==cell["differences"] and item["status"]==status
                and (len(differences)==(3 if status=="failed" else 0)), "执行判定有误")
        if differences:
            require(item["defect"]["created"],"没有关联新缺陷")
        print(build,len(differences),"项差异",*[d["field"] for d in differences])
    require(result["defects"]==1 and not result["page_errors"] and
            result["formal"]==dict(total=2,passed=1,failed=1,skipped=0,pass_rate=0.5),"报告数字或页面错误有变化")
    for key,path in (("offline",HERE/"refunds.json"),("without_storage",folder/"seats.json")):
        rows = read(path)["traces"]
        stored = result[key]
        require(compare.compare(rows,stored["spec"])==stored, "无法重算导入结果")
        require(len(stored["counterexamples"])==1 and len(stored["support"])==1,"缺少导入的反例")
        if key=="without_storage":
            require(all(s["storage"]=="unobserved" and "db" not in s and "before" not in s
                        for r in rows for s in r["steps"]) and not stored["counterexamples"][0]["control"],
                    "缺失的读库数据被错误引用")
        else:
            require(len(stored["unknown"])==1,"缺失读数未归类")
    print("导入对照、未读库证据和正式报告核对通过。此检查未重新执行被测应用。")


if __name__=="__main__":
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("folder",type=Path,nargs="?",default=ROOT/"docs/form-counterexamples/sample")
    verify(cli.parse_args().folder)
