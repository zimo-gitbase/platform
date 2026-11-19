"""失败归因：先规则、后 AI。

目的不是“多一个标签”，而是让噪音不进缺陷库：
- 环境类失败（连不上、超时、浏览器没装）默认不建 BUG，只记归因；
- 契约类（404/405/415）提示补契约，而不是当产品缺陷；
- 产品类（5xx/断言失败）照常建单；
- 不确定时才请大模型判断，且结论里必须带证据片段。
"""
from __future__ import annotations

import re

ENV_SIGNATURES = [
    (r"ECONNREFUSED|Connection ?refused|ConnectionRefused|ConnectionError|Max retries exceeded", "目标服务未启动或端口不通"),
    (r"Name or service not known|getaddrinfo|ENOTFOUND|nodename nor servname", "域名解析失败"),
    (r"timed out|TimeoutError|ReadTimeout|ConnectTimeout|ETIMEDOUT|socket\.timeout", "请求超时（目标无响应或过慢）"),
    (r"net::ERR_CONNECTION|ERR_CONNECTION_REFUSED|ERR_NAME_NOT_RESOLVED", "浏览器侧连接失败"),
    (r"Executable doesn't exist|playwright install|browserType.launch", "浏览器/驱动未安装"),
    (r"certificate|SSL: CERTIFICATE_VERIFY_FAILED", "证书校验失败（环境）"),
    (r"ModuleNotFoundError|ImportError: No module named", "运行环境缺依赖"),
]

CONTRACT_SIGNATURES = [
    (r"\b404\b", "路径不存在：接口契约与实际路由不一致"),
    (r"\b405\b", "方法不允许：契约声明的方法与实际不符"),
    (r"\b415\b", "媒体类型不支持：请求体类型与契约不符"),
]

DATA_SIGNATURES = [
    (r"\b401\b", "未认证：缺少 token / 登录态失效"),
    (r"\b403\b", "无权限：账号角色不足或越权拦截"),
]

PRODUCT_SIGNATURES = [
    (r"\b5\d\d\b", "服务端 5xx"),
    (r"AssertionError|expect\(|toBe\(|assert ", "断言失败"),
]


def rule_classify(output: str, status: str) -> dict | None:
    text = output or ""
    for pattern, reason in ENV_SIGNATURES:
        if re.search(pattern, text, re.I):
            return {"category": "environment", "confidence": 0.9, "reason": reason,
                    "action": "检查被测服务/端口/依赖是否就绪后重跑；本次不建缺陷", "source": "rule"}
    for pattern, reason in CONTRACT_SIGNATURES:
        if re.search(pattern, text):
            return {"category": "contract", "confidence": 0.7, "reason": reason,
                    "action": "核对 OpenAPI/路由声明，修正契约或路径后重跑", "source": "rule"}
    for pattern, reason in DATA_SIGNATURES:
        if re.search(pattern, text):
            return {"category": "data", "confidence": 0.65, "reason": reason,
                    "action": "补充测试账号/登录态或调整账号权限后重跑", "source": "rule"}
    for pattern, reason in PRODUCT_SIGNATURES:
        if re.search(pattern, text):
            return {"category": "product", "confidence": 0.6, "reason": reason + "（疑似产品缺陷）",
                    "action": "按失败证据定位并修复，修复后回归", "source": "rule"}
    if status == "failed":
        return {"category": "unknown", "confidence": 0.3, "reason": "未能从输出中识别明确类别",
                "action": "建议人工复核，或调用 AI 归因", "source": "rule"}
    return None


SYSTEM = """你是资深测试架构师。给定一条自动化执行失败的结果，判断失败类别并给出可执行建议。
只能依据给到的输出与上下文，不要臆造业务背景。输出严格 JSON：
{"category": "environment|product|data|contract|flaky|unknown",
 "confidence": 0-1, "reason": "一句话，引用输出里的关键证据",
 "action": "下一步具体动作", "evidence_quote": "输出中的原文片段（<=120字）"}"""


def classify(outcome: dict, *, use_llm: bool = False, context: str = "") -> dict:
    output = outcome.get("output") or ""
    status = "failed" if not outcome.get("passed") else "passed"
    rule = rule_classify(output, status)
    if rule and (not use_llm or rule["category"] == "environment" or rule["confidence"] >= 0.85):
        return rule
    if use_llm:
        from apps.core import llm
        result = llm.chat_json(SYSTEM, (context + "\n\n执行输出:\n" + output)[:6000])
        if isinstance(result, dict) and result.get("category"):
            result.setdefault("source", "llm")
            result.setdefault("confidence", 0.5)
            return result
    return rule or {"category": "unknown", "confidence": 0.3,
                    "reason": "无法判定", "action": "人工复核", "source": "rule"}
