"""按需求智能生成用例（规则模板策略，LLM 接入点预留）。

策略：从需求标题与内容提取功能点，按四类模板生成用例并挂钩需求当前版本：
正向主流程、空值/必填异常、权限越权、边界/异常输入。后续接入大模型时只需替换
本模块的候选生成函数，挂钩与版本逻辑不变。用例来源统一标记 ai_generated 以示区分。
"""
from __future__ import annotations
from django.db import transaction

TEMPLATES = [
    ("正向", "{title} - 正向主流程验证", "按需求描述的正常路径完整操作一遍", "结果与需求验收标准一致"),
    ("异常", "{title} - 空值与必填校验", "关键输入留空或缺失必填项后提交", "系统给出明确校验提示且不产生脏数据"),
    ("权限", "{title} - 未授权访问拦截", "以未登录或无权限角色访问该功能/接口", "被拒绝访问（401/403）且不泄露数据"),
    ("边界", "{title} - 边界与异常输入", "输入超长、特殊字符、极值等边界数据", "系统稳定处理不崩溃，给出合理提示"),
]

def _llm_cases(req, kb_text: str = "") -> list[dict] | None:
    """大模型按需求内容生成贴合业务的用例；失败返回 None 走规则模板。"""
    from apps.core import llm
    if not llm.configured():
        return None
    version = req.versions.order_by("-version_no").first()
    body = version.content if version else req.title
    result = llm.chat_json(
        "你是资深测试工程师。根据需求生成 4-6 条测试用例，覆盖正向、异常、权限、边界。"
        "用例标题必须写成三段式：‘<被测对象> · <场景/条件> · <可观察预期>’（用 · 分隔），"
        "例如‘同步码 · 输入 11 位超长码 · 拒绝绑定并提示长度限制’。"
        "只输出 JSON 数组，每项 {\"title\": \"三段式标题\", \"kind\": \"api 或 ui 或 app\", "
        "\"step\": \"操作步骤\", \"expect\": \"预期结果\"}，不要输出其他文字。",
        (f"{kb_text}\n\n" if kb_text else "") + f"需求标题：{req.title}\n需求内容：\n{body[:6000]}")
    if not isinstance(result, list) or not result:
        return None
    cases = []
    for item in result:
        if isinstance(item, dict) and item.get("title"):
            cases.append({"title": str(item["title"])[:300],
                          "kind": item.get("kind") if item.get("kind") in ("api", "ui", "app") else "api",
                          "step": str(item.get("step", "")), "expect": str(item.get("expect", ""))})
    return cases or None

@transaction.atomic
def generate_cases_for_requirement(req, user=None, kinds: list[str] | None = None) -> list:
    from apps.testcases.models import TestCase, TestCaseVersion
    from apps.traceability.models import RequirementCaseLink
    created = []
    existing_titles = set(req.case_links.values_list("testcase__title", flat=True))
    from apps.testcases.services import _next_code
    from apps.projects import knowledge as _kb
    kb_text, kb_refs = _kb.retrieve(req.project, f"{req.title}\n")
    llm_items = _llm_cases(req, kb_text) if kinds is None else None
    if llm_items:
        plan = [(item["title"], item["kind"], item["step"], item["expect"]) for item in llm_items]
    else:
        selected = [tpl for tpl in TEMPLATES if kinds is None or tpl[0] in kinds]
        plan = [(tpl[1].format(title=req.title)[:300], "api", tpl[2], tpl[3]) for tpl in selected]
    from apps.testcases.standard import normalize_case
    from apps.projects.platforms import platform_plan, infer_test_type
    plan_info = platform_plan(req.project, req)
    for title, kind, step, expect in plan:
        norm = normalize_case(title, kind, steps=[{"action": step, "expected": expect}],
                              preconditions=f"来源需求 {req.code} v{req.current_version}")
        if norm["title"] in existing_titles:
            continue
        tags = ["规则生成"]
        for p in plan_info["platforms"]:
            tags.append(f"platform:{p}")
        tags.append(f"类型:{infer_test_type(title + ' ' + (req.title or ''))}")
        if plan_info["unsupported"]:
            tags.append("平台未适配")
        case = TestCase.objects.create(project=req.project, code=_next_code(req.project),
                                       title=norm["title"], kind=kind,
                                       module=req.module or "",
                                       maintainer=user,
                                       iteration=req.iteration, current_version=1,
                                       status="needs_review" if plan_info["unsupported"] else "draft",
                                       priority=norm["priority"], tags=tags,
                                       origin="llm" if llm_items else "rule")
        TestCaseVersion.objects.create(
            testcase=case, version_no=1,
            preconditions=norm["preconditions"],
            steps=norm["steps"], source="ai_generated", created_by=user,
            test_data={"knowledge_refs": kb_refs} if kb_refs else {})
        RequirementCaseLink.objects.create(requirement=req, requirement_version=req.current_version,
                                           testcase=case, testcase_version=1, created_by=user)
        created.append(case)
    return created
