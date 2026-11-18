"""安全发现的 AI 分诊分析（Steven 2026-11-14 要求）。

定位：引擎原文（说明/依据/建议/参考）是事实层，本模块在其之上叠加一层 AI 解读——
通俗解释、结合目标的实际风险、可落地的修复步骤、修复优先度与误报提示，全部中文。
边界：
- 只有人工点「AI 分析」才调用大模型（成本可控），不自动跑；
- AI 内容只写入 finding 的 ai 子对象与运行的 ai_summary，明确标注模型生成，
  绝不改写引擎原文字段，也不影响指纹/新增判定/自动建单逻辑；
- 大模型未配置或调用失败时明确返回原因，原始发现不受任何影响。
"""
from __future__ import annotations

import json

from django.utils import timezone

from apps.core import llm

MAX_FINDINGS = 25  # 单次分析上限（按严重度排序取前 N），控制 token 与时延
SEVERITY_RANK = {"high": 0, "medium": 1, "low": 2, "info": 3}

SYSTEM_PROMPT = (
    "你是资深应用安全工程师，为自动化测试平台的安全扫描结果做中文分诊分析。"
    "读者是开发与测试人员。要求：通俗但准确，不堆术语；风险判断要结合给出的目标与位置，"
    "不夸大、不用「可能导致严重后果」这类空话；修复步骤要具体可执行，有示例配置/代码时给出简短示例。"
    "只输出一个 JSON 对象，不要输出任何其他文字。"
)


def _payload(run) -> list[dict]:
    ordered = sorted(enumerate(run.findings),
                     key=lambda t: SEVERITY_RANK.get(t[1].get("severity", "info"), 3))
    items = []
    for idx, f in ordered[:MAX_FINDINGS]:
        items.append({
            "index": idx,
            "engine": f.get("engine", ""), "rule": f.get("rule", ""),
            "severity": f.get("severity", ""), "title": f.get("title", ""),
            "location": f.get("location", ""),
            "description": (f.get("description") or "")[:600],
            "engine_solution": (f.get("solution") or "")[:400],
            "evidence": (f.get("evidence") or "")[:300],
        })
    return items


def analyze_run(run) -> dict:
    """对一次已完成扫描运行做 AI 分析。返回 {"ok": bool, "message": str, ...}。"""
    if run.status != "completed":
        return {"ok": False, "message": "只有已完成的扫描运行可以做 AI 分析"}
    if not run.findings:
        return {"ok": False, "message": "本次扫描没有发现，无需分析"}
    if not llm.configured():
        return {"ok": False, "message": "大模型未配置（MAGPIE_API_BASE / MAGPIE_API_KEY），AI 分析不可用；引擎原始发现不受影响"}
    items = _payload(run)
    user_prompt = (
        f"项目：{run.project.name}\n扫描引擎：{run.engine}\n扫描目标：{run.target}\n"
        f"发现共 {len(run.findings)} 条，本次分析其中 {len(items)} 条（按严重度排序）。\n\n"
        "发现列表（JSON）：\n" + json.dumps(items, ensure_ascii=False) + "\n\n"
        "请输出 JSON，结构为：\n"
        '{"summary": "对整批发现的整体研判，2-4 句中文：主要风险面、最该先处理什么", '
        '"items": [{"index": 0, '
        '"explain": "通俗解释：这个问题到底是什么", '
        '"risk": "结合该目标/位置的实际风险与可利用性判断", '
        '"fix": "具体修复步骤，可带简短的配置或代码示例", '
        '"priority": "高|中|低（修复优先度）", '
        '"false_positive": "是否可能误报、如何人工确认，一句话；不像误报就写无"}]}\n'
        "items 必须覆盖上面每一个 index。"
    )
    result = llm.chat_json(SYSTEM_PROMPT, user_prompt, timeout=180)
    if not isinstance(result, dict) or not isinstance(result.get("items"), list):
        return {"ok": False, "message": "大模型调用失败或返回格式不可解析，请稍后重试；原始发现不受影响"}
    by_index = {}
    for it in result["items"]:
        if isinstance(it, dict) and isinstance(it.get("index"), int):
            by_index[it["index"]] = it
    findings = [dict(f) for f in run.findings]
    analyzed = 0
    for idx, f in enumerate(findings):
        it = by_index.get(idx)
        if not it:
            continue
        f["ai"] = {
            "explain": str(it.get("explain", ""))[:2000],
            "risk": str(it.get("risk", ""))[:2000],
            "fix": str(it.get("fix", ""))[:4000],
            "priority": str(it.get("priority", ""))[:10],
            "false_positive": str(it.get("false_positive", ""))[:500],
        }
        analyzed += 1
    if analyzed == 0:
        return {"ok": False, "message": "大模型未返回任何条目的分析，请稍后重试"}
    run.findings = findings
    run.ai_summary = str(result.get("summary", ""))[:2000]
    run.ai_model = llm.resolve_model() or ""
    run.ai_analyzed_at = timezone.now()
    run.save(update_fields=["findings", "ai_summary", "ai_model", "ai_analyzed_at"])
    skipped = len(run.findings) - len(items)
    message = f"AI 分析完成：已分析 {analyzed} 条发现"
    if skipped > 0:
        message += f"（发现总数 {len(run.findings)}，本次按严重度只取前 {MAX_FINDINGS} 条，其余 {skipped} 条未分析）"
    return {"ok": True, "message": message, "analyzed": analyzed}
