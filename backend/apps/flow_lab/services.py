"""Versioned exploration, human review, frozen plan generation and fault experiments."""
from django.db import transaction
from django.db.models import F
from django.utils import timezone

from apps.codegen.models import CodeVersion
from apps.executions.services import run_code_content
from apps.projects.models import Project
from apps.requirements_mgmt import behavior_review as review
from apps.requirements_mgmt.models import BehaviorReview, FlowStudy, FlowCampaign
from . import analysis, oracle, probe, journeys
from .forms import compare, driver, museum
from .exploration import browser, checks, graph, search
from .recovery import driver as recovery, settlement, windows
from .crossmodule import driver as ticket_driver, evidence as ticket_evidence


def source_notes(adapter):
    # Read only the registered sample after exploration, never to choose actions or assertions.
    if adapter == recovery.ADAPTER:
        import inspect
        lines, start = inspect.getsourcelines(settlement.consume)
        return [{"ref":f"settlement.py:{start+i}", "note":line.strip()[:170]}
                for i,line in enumerate(lines) if "processed" in line or "INSERT INTO refunds" in line]
    if adapter == ticket_driver.ADAPTER:
        return [{"ref":"crossmodule/fixture.py", "note":"隔离票务应用的事务、事件投递与退款流水实现；仅供定位，不能替代独立业务规则。"}]
    if adapter == driver.ADAPTER:
        import inspect
        lines,start = inspect.getsourcelines(museum.Desk.do_POST)
        return [{"ref":f"museum.py:{start+i}", "note":line.strip()[:170]}
                for i,line in enumerate(lines) if "INSERT INTO bookings" in line or "UPDATE slots" in line]
    if adapter in ("orders","walk-orders"):
        return probe.source_refs()
    if adapter == "walk-library":
        import inspect
        lines,start = inspect.getsourcelines(browser.library.Handler.do_POST)
        return [{"ref":f"library.py:{start+i}", "note":line.strip()[:170]}
                for i,line in enumerate(lines) if "UPDATE device" in line or "INSERT INTO audit" in line]
    return []


@transaction.atomic
def create(project, user, traces, adapter, exploration=None):
    owned = adapter == "orders"
    journey = adapter in journeys.ADAPTERS
    fingerprint = journeys.version(adapter) if journey else probe.version() if owned else "observations-v1"
    study = FlowStudy.objects.create(project=project, adapter=adapter, traces=traces, created_by=user,
                                     fingerprint=fingerprint, exploration=exploration or {},
                                     sources=source_notes(adapter))
    if journey:
        add_paths(study, traces)
        return study
    scenarios, draft = [], {}
    for t in traces:
        prefix = f"flow-{study.pk}-{t['key']}"
        suggestion = analysis.propose(t)
        draft[t["key"]] = {**suggestion, "decision_ref":"", "claim":"", "resolution":"", "rules":[]}
        scenarios.append({"key":prefix, "title":t["title"],
                          "context":("隔离订单 · 库存 1 件，单价 3600 分" if owned else "导入的脱敏轨迹")
                                    + " · " + suggestion["verification"][:1100],
                          "observations":analysis.observations(t, prefix, study.sources)})
    points = review.ingest(project, scenarios)
    BehaviorReview.objects.filter(project=project, pk__in=[p.pk for p in points]).update(study=study)
    study.draft = draft if owned else {}
    study.save(update_fields=["draft"])
    return study


def add_paths(study, traces):
    records = []
    for trace in traces:
        key = f"flow-{study.pk}-{trace['key']}"
        reads = analysis.observations(trace,key,study.sources)
        context = journeys.ADAPTERS[study.adapter] + " · " + analysis.propose(trace)["verification"]
        if study.adapter == recovery.ADAPTER:
            requests = trace["steps"][0]["requests"]
            reads.append({"kind":"api","facet":"concurrency","ref":key+"/1/overlap",
                          "note":f"服务端处理区间重叠 {recovery.overlap(requests)} 微秒。"
                                 + " ".join(f"{r['path']} 返回 {r['http']}" for r in requests)})
            for i, step in enumerate(trace["steps"],1):
                for layer, kind, field in (("ui","ui","回执分"),("api","api","回执分"),("db","data","refunded")):
                    if field in step[layer]:
                        value = step[layer][field]
                        reads.append({"kind":kind,"facet":"data","signal":f"第 {i} 步累计退款",
                                      "value":value,"ref":f"{key}/{i}/{layer}/{field}",
                                      "note":f"{step['action']} 后 {layer}.{field} 记录 {value} 分"})
            reads.extend({**s,"kind":"code","facet":"dependency"} for s in study.sources
                         if not any(r["ref"]==s["ref"] for r in reads))
        if study.adapter == driver.ADAPTER:
            first,last = trace["steps"]
            context += " 输入" + "、".join(f"{k}={v}" for k,v in first["inputs"].items())
            # The fixture adapter explicitly maps these measurements to the same booking.
            if last["api"]["http"]==201:
                for label,kind,payload in (("填报","ui",first["inputs"]),("弹窗","ui",first["ui"]),
                        ("确认响应","api",last["api"]),("凭证","ui",last["ui"]),
                        ("预约表","data",last["db"]),("刷新后","ui",last["reload"])):
                    reads.append({"kind":kind,"facet":"data","signal":"预约人数","value":payload["人数"],
                                  "ref":f"{key}/人数/{label}","note":f"{label}人数 {payload['人数']}"})
                reads.extend({**s,"kind":"code","facet":"dependency"} for s in study.sources)
        records.append(BehaviorReview(project=study.project,study=study,scenario_key=key,
                       title=trace["title"],context=context,observations=[review.observation(o) for o in reads]))
    BehaviorReview.objects.bulk_create(records)
    from apps.projects.standards import invalidate_report_cache
    transaction.on_commit(invalidate_report_cache)


def challenge(study, revision, spec, *, temporal=False):
    if temporal and study.adapter not in ("import", recovery.ADAPTER, ticket_driver.ADAPTER):
        raise ValueError("请选择补偿样例或导入轨迹")
    if not temporal and study.adapter not in ("import",driver.ADAPTER,ticket_driver.ADAPTER):
        raise ValueError("请选择表单、票务或导入轨迹")
    if type(revision) is not int or revision!=study.revision:
        raise review.ReviewConflict("观察记录已有更新，请刷新后重试")
    # Store only validated questions. Compute witnesses from immutable raw observations.
    if temporal:
        windows.validate(study.traces,spec)
    else:
        compare.compare(study.traces,spec)
    key = "windows" if temporal else "questions"
    history = study.exploration.get(key,[])
    updated = {**study.exploration,key:[spec]+[s for s in history if s!=spec][:19]}
    if not FlowStudy.objects.filter(pk=study.pk,revision=revision).update(
            exploration=updated,revision=F("revision")+1,updated_at=timezone.now()):
        raise review.ReviewConflict("已有新分析，请刷新后查看")
    study.refresh_from_db()


def hypothesis(study, index):
    if study.adapter != "import":
        raise ValueError("仅用于脱敏轨迹中尚未操作的控件")
    gaps = graph.graph(study.traces)["missing"]
    if type(index) is not int or not 0 <= index < len(gaps):
        raise ValueError("未找到指定缺口")
    gap = gaps[index]
    ref = f"flow-{study.pk}-{gap['key']}/{gap['step']}/{gap['phase']}"
    title = f"{gap['role']} · {gap['action']} 的可用条件与影响"
    context = (f"轨迹 {ref}，界面 {gap['view']}，状态 {gap['state']}，角色 {gap['role']}。"
               f"{gap['reason']}。需确认显示与可用条件，再补充实际操作、接口和数据变化。")
    point, = review.ingest(study.project,[{
        "key":f"gap-{study.pk}-{index}", "title":title,"context":context,
        "observations":[{"kind":"dependency","facet":"flow","ref":ref,"note":context}]
    }])
    return point


def expand(study, revision, index):
    if study.adapter not in browser.ADAPTERS:
        raise ValueError("只有已注册的隔离应用可以继续探索")
    if type(revision) is not int or revision != study.revision or study.fingerprint != checks.version(study.adapter):
        raise review.ReviewConflict("探索版本已变化，请刷新核对")
    trace, meta = search.extend(study,index)
    with transaction.atomic():
        if not FlowStudy.objects.filter(pk=study.pk,revision=revision).update(
                traces=study.traces+[trace], exploration=meta, revision=F("revision")+1, updated_at=timezone.now()):
            raise review.ReviewConflict("已有新路径，请刷新后查看")
        add_paths(study,[trace])
        study.refresh_from_db()


def advance(study, revision):
    if type(revision) is not int or study.adapter != "orders":
        raise ValueError("需要本地样例和有效的版本号")
    if not FlowStudy.objects.filter(pk=study.pk, revision=revision, published_at__isnull=True).update(
            revision=F("revision")+1, updated_at=timezone.now()):
        raise review.ReviewConflict("流程已发布或有更新，请刷新核对")
    study.refresh_from_db()


@transaction.atomic
def save(study, revision, changes):
    advance(study, revision)
    if not isinstance(changes,dict) or not changes or set(changes) - set(study.draft):
        raise ValueError("请核对会审场景标识")
    for trace in study.traces:
        key = trace["key"]
        if key not in changes:
            continue
        entry = changes[key]
        if not isinstance(entry,dict) or set(entry) - set(study.draft[key]):
            raise ValueError("会审仅接受独立规则和复核意见")
        values = {}
        for k,v in entry.items():
            if k == "rules":
                if v != []:
                    oracle.validate(trace, v)
                values[k] = v
            else:
                values[k] = review._text(v, k, 1500, False)
        study.draft[key].update(values)
    study.save(update_fields=["draft","updated_at"])


def indexed_points(study):
    prefix = f"flow-{study.pk}-"
    return {p.scenario_key.removeprefix(prefix):p for p in
            study.points.filter(project=study.project).select_related("reviewed_by","testcase","requirement_version__requirement")}


@transaction.atomic
def publish(study, revision, user):
    Project.objects.select_for_update().get(pk=study.project_id)
    advance(study, revision)
    if study.fingerprint != probe.version():
        raise review.ReviewConflict("适配器已升级，请重新采集")
    from .publication import materialize
    materialize(study, indexed_points(study), user)


def frozen_suite(study):
    if not study.plan_id or not study.published_at or study.adapter != "orders":
        raise ValueError("请先审批并生成冻结计划")
    if study.fingerprint != probe.version():
        raise review.ReviewConflict("执行器版本已变更，请重新采集和复核")
    items = study.plan.snapshot["cases"]
    points = indexed_points(study)
    if len(items) != len(study.traces) or not items or set(points) != {t["key"] for t in study.traces}:
        raise ValueError("计划与采集场景不一致")
    versions = {v.artifact_id:v for v in CodeVersion.objects.filter(
        artifact_id__in=[i["artifact_id"] for i in items], version_no=1, based_on_testcase_version=1,
        artifact__testcase__project=study.project).select_related("artifact")}
    scripts = []
    for item,trace in zip(items,study.traces):
        point = points[trace["key"]]
        if point.testcase_id != item["testcase_id"] or not point.testcase_id:
            raise ValueError("计划的用例关联已变更")
        req = point.requirement_version
        if (not req or item.get("blocked_reason") or item.get("code") != point.testcase.code
                or item.get("requirement_refs") != [{"id":req.requirement_id, "code":req.requirement.code,
                                                     "version":req.version_no}]):
            raise ValueError("冻结的需求与用例引用不一致")
        version = versions.get(item["artifact_id"])
        if (not version or version.artifact.testcase_id != point.testcase_id or item["code_version"] != 1
                or item["testcase_version"] != 1 or item["language"] != "py"):
            raise ValueError("无法还原冻结版本")
        check = oracle.make_check(trace, study.draft[trace["key"]])
        if version.content != oracle.render(point.testcase.code,check):
            raise ValueError("工件与会审快照不符，停止本次执行")
        scripts.append(version.content)
    return "\n".join(scripts)


def run_frozen_plan(plan, target):
    """One pytest session, one disposable store and browser context per approved scenario."""
    from apps.testcases.models import TestCaseVersion
    items = plan.snapshot["cases"]
    versions = {v.testcase_id:v for v in TestCaseVersion.objects.filter(
        testcase__project_id=plan.project_id, testcase_id__in=[i["testcase_id"] for i in items], version_no=1
    ).select_related("testcase__maintainer","testcase__iteration")}
    try:
        study = FlowStudy.objects.get(pk=plan.snapshot["flow_study"], project_id=plan.project_id, plan=plan)
        study.project, study.plan = plan.project, plan
        suite = frozen_suite(study)
        for item,trace in zip(items,study.traces):
            v = versions.get(item["testcase_id"])
            if not v or v.test_data.get("reviewed_check") != oracle.make_check(trace,study.draft[trace["key"]]):
                raise ValueError("无法还原已复核的用例版本")
        result = run_code_content(suite, target, timeout=100)
        row = classify(target.removeprefix("order://"),result,[t["key"] for t in study.traces])
        if row["status"] == "incomplete":
            raise ValueError("本轮执行记录不完整，未判定业务结果。" + row["note"])
        from apps.executions.reviewed_replay import matches_cell
        if any(not matches_cell(versions[item["testcase_id"]].test_data["reviewed_check"],
                                row["cells"][trace["key"]], target)
               for item, trace in zip(items, study.traces)):
            raise ValueError("实际执行记录与冻结的订单路径、断言或目标不一致")
    except (FlowStudy.DoesNotExist, ValueError, KeyError) as exc:
        reason = str(exc) if isinstance(exc, ValueError) else "冻结计划或采集记录已缺失"
        return versions, {key:{"passed":False,"skipped":True,"output":reason,"exit_code":None} for key in versions}
    outcomes = {}
    for item,trace in zip(items,study.traces):
        cell = row["cells"][trace["key"]]
        failed = bool(cell["differences"])
        name = item["code"].lower().replace("-","_")
        outcomes[item["testcase_id"]] = {
            "passed":not failed, "skipped":False, "exit_code":int(failed), "flows":{name:cell},
            "output":"AssertionError: "+cell["summary"] if failed else "已执行全部会审断言"}
    return versions, outcomes


def classify(build, outcome, expected_keys):
    cells = {f["scenario"]:f for f in outcome.get("flows",{}).values()}
    failures = [k for k,cell in cells.items() if cell["differences"]]
    if (outcome.get("skipped") or set(cells) != set(expected_keys)
            or len(cells) != len(outcome.get("flows",{})) or any(c.get("build") != build for c in cells.values()) or
            outcome.get("exit_code") != (1 if failures else 0)):
        return {"status":"incomplete", "cells":cells, "note":outcome.get("output","")[-600:] or "执行记录不完整"}
    if build == "reference":
        status = "invalid" if failures else "passed"
    else:
        status = "detected" if failures else "missed"
    return {"status":status, "cells":cells, "failures":failures}


def uncovered_changes(reference, actual):
    """Unasserted changes are review leads, never expectations or product defects."""
    leads = []
    for key, cell in actual["cells"].items():
        checked = {(r["step"],r["field"]) for r in cell["rules"]}
        for i,(base,step) in enumerate(zip(reference["cells"][key]["steps"], cell["steps"]),1):
            for field in analysis.fields(base):
                if (i, field) in checked:
                    continue
                layer, name = field.split(".")
                left, right = base[layer][name], step[layer].get(name)
                if left != right:
                    leads.append({"scenario":key, "step":i, "field":field, "control":left,
                                  "observed":right, "concurrent":"successes" in step["api"]})
    return leads


def run_variant(study, campaign, revision, build):
    if not isinstance(build,str) or build not in probe.shop.BUILDS:
        raise ValueError("请选择内置的实验版本")
    if campaign.study_id != study.pk or type(revision) is not int or revision != campaign.revision:
        raise review.ReviewConflict("实验进度已变化")
    if build != "reference" and campaign.results.get("reference",{}).get("status") != "passed":
        raise ValueError("请先让全部用例在正常版通过")
    if build in campaign.results and campaign.results[build]["status"] != "incomplete":
        raise review.ReviewConflict("本轮已记录该版本，请创建新一轮再复测")
    suite = frozen_suite(study)
    outcome = run_code_content(suite, "order://"+build, timeout=100)
    row = classify(build, outcome, [t["key"] for t in study.traces])
    if row["status"] != "incomplete":
        from apps.executions.reviewed_replay import matches_cell
        if any(not matches_cell(oracle.make_check(t, study.draft[t["key"]]),
                                row["cells"][t["key"]], "order://"+build)
               for t in study.traces):
            row = {"status":"incomplete", "cells":row["cells"],
                   "note":"实验记录与已复核的路径、断言或目标不一致"}
    if row["status"] == "missed":
        row["uncovered"] = uncovered_changes(campaign.results["reference"], row)
    updated = FlowCampaign.objects.filter(pk=campaign.pk, revision=revision).update(
        results={**campaign.results,build:row}, revision=F("revision")+1, updated_at=timezone.now())
    if not updated:
        raise review.ReviewConflict("另一项实验已写入，请重新载入")
    campaign.refresh_from_db()
    from apps.projects.standards import invalidate_report_cache
    invalidate_report_cache()


def experiment_data(campaign):
    if campaign is None:
        return None
    results = campaign.results
    detected = sum(r["status"] == "detected" for r in results.values())
    missed = sum(r["status"] == "missed" for r in results.values())
    score = detected/len(probe.MUTANTS) if detected+missed == len(probe.MUTANTS) else None
    return {"id":campaign.pk, "revision":campaign.revision, "results":results,
            "detected":detected, "missed":missed, "total":len(probe.MUTANTS), "score":score}


def detail(study):
    points = indexed_points(study)
    rows = []
    for t in study.traces:
        p = points[t["key"]]
        rows.append({**t, "point":p.pk, "assessment":review.assessment(p.observations),
                     "reviewer":p.reviewed_by.get_username() if p.reviewed_by_id else "",
                     "case_id":p.testcase_id, "plan_id":p.plan_id, "proposal":analysis.propose(t),
                     "steps":[{**s, "title":analysis.title(s), "fields":analysis.fields(s),
                               "changes":analysis.diff(s),
                               **({"consistency":ticket_evidence.summarize(s)} if "checkpoint" in s else {})}
                              for s in t["steps"]]})
    names = {k:analysis.LAYERS[k.split(".")[0]]+" · "+analysis.NAMES.get(k.split(".")[1],k.split(".")[1])
             for k in analysis.FIELD_TYPES}
    comparisons = None
    if study.adapter in ("import",driver.ADAPTER,ticket_driver.ADAPTER):
        comparisons = {**compare.catalog(study.traces),"suggestions":compare.suggestions(study.traces),
                       "history":[compare.compare(study.traces,s) for s in study.exploration.get("questions",[])]}
    timeline = None
    if study.adapter in ("import",recovery.ADAPTER,ticket_driver.ADAPTER):
        timeline = {"fields":windows.catalog(study.traces),
                    "history":[windows.compare(study.traces,s) for s in study.exploration.get("windows",[])]}
    return {"id":study.pk, "adapter":study.adapter, "revision":study.revision, "draft":study.draft,
            "timeline":timeline,
            "comparisons":comparisons,
            "exploration":study.exploration,"graph":graph.graph(study.traces),
            "version":study.fingerprint, "traces":rows, "sources":study.sources, "model":analysis.model(study.traces),
            "published_at":study.published_at, "plan_id":study.plan_id, "fields":names,
            "numeric":[k for k,v in analysis.FIELD_TYPES.items() if v is int],
            "mutants":probe.MUTANTS, "campaign":experiment_data(study.campaigns.order_by("-pk").first()),
            "history":list(study.campaigns.order_by("-pk").values_list("pk",flat=True)[:30])}
