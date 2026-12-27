"""Publish an approved batch atomically using the standard entities and link semantics."""
from django.db import connection, transaction
from django.utils import timezone

from apps.codegen.gate import enforce_generated
from apps.codegen.models import TestCodeArtifact, CodeVersion
from apps.executions.models import TestPlan
from apps.projects.standards import invalidate_report_cache
from apps.requirements_mgmt.behavior_review import validate_decision, ReviewConflict
from apps.requirements_mgmt.models import BehaviorReview, Requirement, RequirementVersion, RequirementEvidence
from apps.testcases.models import TestCase, TestCaseVersion
from apps.testcases.standard import compose_title, normalize_case
from apps.traceability.models import RequirementCaseLink
from . import oracle


def _codes(manager, prefix):
    reserved = set(manager.values_list("code", flat=True))
    n = len(reserved)
    while True:
        n += 1
        candidate = f"{prefix}-{n:03d}"
        if candidate not in reserved:
            yield candidate


def _insert(rows):
    # MySQL does not return generated PKs for bulk insert.
    if connection.features.can_return_rows_from_bulk_insert:
        type(rows[0]).objects.bulk_create(rows)
    else:
        for row in rows:
            row.save(force_insert=True)


@transaction.atomic
def materialize(study, points, user):
    project = study.project
    req_codes = _codes(project.requirements, "REQ")
    case_codes = _codes(project.testcases, "TC")
    ordered = []
    for trace in study.traces:
        key = trace["key"]
        p = points.get(key)
        if not p or p.published_at or p.requirement_version_id or p.testcase_id:
            raise ReviewConflict("场景已变更，请重新采集")
        d = study.draft[key]
        p.decision = {k:v for k,v in d.items() if k != "rules"}
        p.decision["mode"] = "flow"
        try:
            validate_decision(p)
            check = oracle.make_check(trace, d)
        except ValueError as exc:
            raise ValueError(f"{trace['title']} · {exc}") from exc
        steps = oracle.case_steps(check)
        title = compose_title(p.title, f"{len(steps)} 步", d["claim"][:100])
        normalized = normalize_case(title, "ui", steps=steps, preconditions=p.context)
        p.testcase = TestCase(project=project, code=next(case_codes), kind="ui", title=normalized["title"],
                              priority=normalized["priority"], status="active", tags=["证据复核","流程验证"],
                              maintainer=user, origin="rule", module="订单流程")
        req = Requirement(project=project, title=p.title, code=next(req_codes), module="订单流程", owner=user)
        criterion = "\n".join(f"{s['action']} → {s['expected']}" for s in steps)
        p.requirement_version = RequirementVersion(requirement=req, created_by=user, content=d["claim"],
            version_no=1, source="manual",
            acceptance_criteria=f"{d['verification']}\n{criterion}\n判定依据 {d['decision_ref']}")
        code = oracle.render(p.testcase.code,check)
        enforce_generated(code, "py")
        ordered.append((p, normalized, check, code))
    rows = [item[0] for item in ordered]
    _insert([p.requirement_version.requirement for p in rows])
    _insert([p.requirement_version for p in rows])
    _insert([p.testcase for p in rows])
    artifacts = [TestCodeArtifact(testcase=p.testcase, kind="ui", language="py",
        file_path=f"generated/ui/test_{p.testcase.code.lower().replace('-', '_')}.py") for p in rows]
    _insert(artifacts)
    RequirementEvidence.objects.bulk_create([
        RequirementEvidence(requirement_version=p.requirement_version, source_type="review_record",
                            file_path=f"review:{p.pk}/{i}", source_ref=row["ref"],snippet=row["note"])
        for p in rows for i,row in enumerate(p.observations,1)])
    TestCaseVersion.objects.bulk_create([
        TestCaseVersion(testcase=p.testcase, version_no=1, steps=norm["steps"], created_by=user,
                        preconditions=norm["preconditions"], source="rule",
                        test_data={"behavior_review_id":p.pk, "flow_study":study.pk, "review_revision":p.revision+1,
                                   "decision_ref":check["decision_ref"], "reviewed_check":check})
        for p,norm,check,_ in ordered])
    RequirementCaseLink.objects.bulk_create([
        RequirementCaseLink(requirement=p.requirement_version.requirement, requirement_version=1,
                            testcase=p.testcase, testcase_version=1, created_by=user) for p in rows])
    CodeVersion.objects.bulk_create([
        CodeVersion(artifact=a, version_no=1, content=item[3], based_on_testcase_version=1, created_by=user,
                    source="regenerated", change_note="从已复核的流程规则生成") for a,item in zip(artifacts,ordered)])
    snapshot = []
    for p,artifact in zip(rows,artifacts):
        req = p.requirement_version.requirement
        snapshot.append({"testcase_id":p.testcase.pk, "code":p.testcase.code, "testcase_version":1,
                         "artifact_id":artifact.pk, "language":"py", "code_version":1, "blocked_reason":"",
                         "requirement_refs":[{"id":req.pk,"code":req.code,"version":1}]})
    study.plan = TestPlan.objects.create(project=project, name=f"订单流程验证 · 第 {study.pk} 组",
                                          snapshot={"flow_study":study.pk,"cases":snapshot})
    study.published_at = timezone.now()
    study.save(update_fields=["plan","published_at","updated_at"])
    for p in rows:
        p.testcase_id = p.testcase.pk
        p.requirement_version_id = p.requirement_version.pk
        p.reviewed_by, p.plan = user, study.plan
        p.revision += 1
        p.published_at = p.updated_at = study.published_at
    BehaviorReview.objects.bulk_update(rows, ["decision","revision","reviewed_by","plan","testcase",
                                              "requirement_version","published_at","updated_at"])
    transaction.on_commit(invalidate_report_cache)
