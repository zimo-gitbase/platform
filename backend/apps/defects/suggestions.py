"""修复建议（规则分析）：补丁方向、可能根因、验证步骤。只给建议，不直接改被测项目代码。"""
from __future__ import annotations

CAUSE_RULES = [
    ("assert", "断言不符：接口实际返回与用例预期不一致，优先核对接口实现与需求/契约是否变更"),
    ("ConnectionError", "连接失败：被测服务未启动或地址/端口不对，先查环境再查代码"),
    ("Timeout", "超时：被测服务响应慢或网络问题，查服务负载与慢查询"),
    ("404", "接口返回 404：路径变更、未部署或路由未注册，核对最新接口清单"),
    ("500", "接口返回 500：服务端异常，查被测服务日志堆栈定位"),
    ("SyntaxError", "生成代码语法错误：属用例代码问题，在代码页修正后重新执行"),
]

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

def build_fix_suggestion(defect) -> dict:
    evidence_text = ""
    link = defect.case_links.select_related("execution_result").first()
    if link and link.execution_result:
        evidence_text = str(link.execution_result.evidence.get("output", ""))[:4000]
    llm_part = _llm_suggestion(defect, evidence_text)
    if llm_part:
        causes = llm_part["possible_causes"]
    else:
        causes = [msg for key, msg in CAUSE_RULES if key.lower() in evidence_text.lower()]
        if not causes:
            causes = ["未从日志匹配到已知模式：请按复现步骤手工定位，补充日志后重新分析"]
    regression = [{"id": l.testcase.id, "code": l.testcase.code}
                  for l in defect.case_links.select_related("testcase").all()]
    steps = (llm_part or {}).get("steps") or [
            "1. 按 BUG 复现步骤在测试环境稳定复现",
            "2. 对照关联需求的当前版本，确认预期行为是否已变更",
            "3. 在被测项目中修复根因（平台只给建议，不直接改被测代码）",
            "4. 部署到测试环境后，用下方回归用例重新执行验证",
            "5. 验证通过后将 BUG 状态改为已验证/关闭",
        ]
    return {
        "summary": f"缺陷 {defect.code} 的修复建议（{'大模型分析' if llm_part else '规则分析'}生成，修复后必须回归验证）",
        "possible_causes": causes,
        "steps": steps,
        "regression_testcases": regression,
    }
