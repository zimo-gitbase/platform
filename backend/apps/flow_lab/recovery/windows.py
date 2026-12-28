"""Bounded, data-only comparisons on ordered checkpoints, including imported observations."""
from ..exploration import checks
from ..crossmodule.evidence import summarize


def catalog(traces):
    fields = {}
    for trace in traces:
        for item in checks.choices(trace):
            layer, name = item["field"].split(".",1)
            if not name.strip() or "." in name:
                continue
            key = item["field"],item["numeric"]
            fields[key] = {"field":item["field"],"numeric":item["numeric"],
                           "label":checks.LAYERS[layer]+" · "+checks.NAMES.get(name,name)}
    return list(fields.values())


def validate(traces, spec):
    common = {"field","by","through"}
    if (not isinstance(spec,dict) or set(spec) not in (common|{"expected"},common|{"other"})
            or type(spec["by"]) is not int or type(spec["through"]) is not int
            or not 1<=spec["by"]<spec["through"]<=20):
        raise ValueError("请设置至少两个连续观察点，范围 1 至 20")
    options = catalog(traces)
    types = {row["numeric"] for row in options if row["field"]==spec["field"]}
    if not types:
        raise ValueError("没有该观测字段")
    if "other" in spec:
        if spec["field"]==spec["other"] or not any(
                row["field"]==spec["other"] and row["numeric"] in types for row in options):
            raise ValueError("请选择不同且类型可比的两个字段")
    else:
        value = spec["expected"]
        if not ((True in types and type(value) is int and abs(value)<=9007199254740991)
                or (False in types and type(value) is str and value.strip() and len(value)<=120)):
            raise ValueError("请独立填写与字段类型相符的安全整数或 1 至 120 字的预期")
        if spec["field"]=="api.http" and (type(value) is not int or not 100<=value<=599):
            raise ValueError("请填写有效的 HTTP 状态码")


def read(step, field):
    layer, name = field.split(".")
    return step.get(layer,{}).get(name)


def evaluate(trace, spec):
    samples = []
    for i in range(spec["by"],spec["through"]+1):
        step = trace["steps"][i-1] if i<=len(trace["steps"]) else {}
        left = read(step,spec["field"])
        right = read(step,spec["other"]) if "other" in spec else spec["expected"]
        comparable = type(left) in (int,str) and type(left) is type(right)
        sample = {"step":i,"left":left,"right":right,"match":left==right if comparable else None}
        if "checkpoint" in step:
            boundary = summarize(step)
            if boundary["status"]=="insufficient":
                sample.update(match=None,reason=" ".join(boundary["reasons"]))
        samples.append(sample)
    matches = [s["match"] for s in samples]
    if None in matches or len({type(s["left"]) for s in samples})!=1:
        status = "unknown"
    elif all(matches):
        status = "stable"
    elif True not in matches:
        status = "absent"
    elif False in matches[matches.index(True):]:
        status = "relapse"
    else:
        status = "late"
    return {"key":trace["key"],"samples":samples,"status":status}


def compare(traces, spec):
    validate(traces,spec)
    return {"spec":spec, "rows":[evaluate(t,spec) for t in traces]}


def candidates(point, trace):
    """Only explicitly entered constants can be expanded to supported path assertions."""
    if not trace or point.published_at:
        return []
    options = []
    for spec in point.study.exploration.get("windows",[]):
        if "expected" not in spec or spec["through"]!=len(trace["steps"]):
            continue
        if evaluate(trace,spec)["status"]=="unknown":
            continue
        rules = [{"step":i,"field":spec["field"],"expected":spec["expected"]}
                 for i in range(spec["by"],spec["through"]+1)]
        checks.validate(trace,rules)
        options.append({"spec":spec,"rules":rules})
    return options
