"""修复建议（规则分析）：补丁方向、可能根因、验证步骤。只给建议，不直接改被测项目代码。

两条路径：
- 规则版 build_rule_suggestion：纯本地规则，毫秒级返回，供缺陷详情默认展示；
- 大模型版 build_fix_suggestion：先走 LLM，失败/未配置时回退规则版，供“重新分析”刷新接口用。
"""
from __future__ import annotations

import re

CAUSE_RULES = [
    ("assert", "断言不符：接口实际返回与用例预期不一致，优先核对接口实现与需求/契约是否变更"),
    ("ConnectionError", "连接失败：被测服务未启动或地址/端口不对，先查环境再查代码"),
    (r"\b(?:ReadTimeout|ConnectTimeout|Timeout(?:Error)?|timed out)\b(?!\s*=)", "超时：被测服务响应慢或网络问题，查服务负载与慢查询"),
    (r"\b404\b", "接口返回 404：路径变更、未部署或路由未注册，核对最新接口清单"),
    (r"\b500\b", "接口返回 500：服务端异常，查被测服务日志堆栈定位"),
    ("SyntaxError", "生成代码语法错误：属用例代码问题，在代码页修正后重新执行"),
]

_DEFAULT_STEPS = [
    "按 BUG 复现步骤在测试环境稳定复现",
    "对照关联需求的当前版本，确认预期行为是否已变更",
    "在被测项目中修复根因（平台只给建议，不直接改被测代码）",
    "部署到测试环境后，用下方回归用例重新执行验证",
    "验证通过后将 BUG 状态改为已验证/关闭",
]


def _evidence_text(defect) -> str:
    link = (defect.case_links.filter(execution_result__isnull=False)
            .select_related("execution_result").order_by("-execution_result_id").first())
    if link and link.execution_result:
        return str(link.execution_result.evidence.get("output", ""))[:4000]
    return ""


def _regression_testcases(defect) -> list:
    return [{"id": case_id, "code": code} for case_id, code in
            defect.case_links.values_list("testcase_id", "testcase__code").distinct()]


def _llm_suggestion(defect, evidence_text: str) -> dict | None:
    from apps.core import llm
    if not llm.configured() or not evidence_text:
        return None
    result = llm.chat_json(
        "你是资深测试与开发工程师。根据缺陷标题与执行日志分析根因并给修复建议。"
        "只输出 JSON 对象 {\"possible_causes\": [\"根因1\", ...], \"steps\": [\"步骤1\", ...]}，不要输出其他文字。",
        f"缺陷：{defect.code} {defect.title}\n执行日志节选：\n{evidence_text[:3000]}")
    if isinstance(result, dict) and result.get("possible_causes"):
        return {"possible_causes": [str(x) for x in result["possible_causes"]][:5],
                "steps": [str(x) for x in result.get("steps", [])][:6]}
    return None


def build_rule_suggestion(defect) -> dict:
    """只走本地规则，不调 LLM：缺陷详情默认路径，毫秒级返回。"""
    evidence_text = _evidence_text(defect)
    # pytest echoes generated source lines alongside the actual error.
    errors = [line for line in evidence_text.splitlines() if re.match(r"^E\s+", line)]
    diagnostic = "\n".join(errors) or evidence_text
    causes = [msg for key, msg in CAUSE_RULES if re.search(key, diagnostic, re.I)]
    if not causes:
        causes = ["未从日志匹配到已知模式：请按复现步骤手工定位，补充日志后重新分析"]
    return {
        "summary": f"缺陷 {defect.code} 的修复建议（规则分析生成，修复后必须回归验证）",
        "possible_causes": causes,
        "steps": list(_DEFAULT_STEPS),
        "regression_testcases": _regression_testcases(defect),
    }


def build_fix_suggestion(defect) -> dict:
    """大模型路径：LLM 可用时用 LLM 分析，否则回退规则版。供刷新接口调用。"""
    evidence_text = _evidence_text(defect)
    llm_part = _llm_suggestion(defect, evidence_text)
    if llm_part:
        return {
            "summary": f"缺陷 {defect.code} 的修复建议（大模型分析生成，修复后必须回归验证）",
            "possible_causes": llm_part["possible_causes"],
            "steps": llm_part.get("steps") or list(_DEFAULT_STEPS),
            "regression_testcases": _regression_testcases(defect),
        }
    return build_rule_suggestion(defect)
