"""历史缺陷学习与反哺测试生成引擎（Defect-Feedback Test Engine）。

满足《项目创建概念图纸》L3 自主阶段要求：
“能从评审结论与历史缺陷中学习，下一次生成质量可度量地提升。”

工作原理：
1. 模式挖掘：分析项目的历史缺陷（标题、描述、来源、堆栈），识别高频故障模式（5xx 崩溃、必填校验缺失、越权、注入等）；
2. 靶向合成：针对有故障历史但缺少负向覆盖的接口，自动合成防御性回归用例（Negative/Defensive Testcases）；
3. 学习度量：量化输出历史缺陷模式的回归覆盖率与改进对比，确保测试生成从“通用模板”进化为“针对历史踩坑精准防御”。
"""
from __future__ import annotations

import re
from collections import Counter
from django.utils import timezone

from apps.defects.models import Defect
from apps.testcases.models import TestCase
from apps.testcases.services import create_testcase
from apps.testcases.standard import compose_title


def analyze_defect_patterns(project) -> dict:
    """分析项目历史缺陷，提取高风险端点与故障模式。"""
    defects = list(Defect.objects.filter(project=project))
    if not defects:
        return {
            "total_defects": 0,
            "patterns": [],
            "high_risk_endpoints": [],
            "source_distribution": {},
            "recommendations": ["当前项目无历史缺陷，建议基于契约与探索式测试建立初始基线。"]
        }

    sources = Counter(d.source or "manual" for d in defects)
    severities = Counter(d.severity or "medium" for d in defects)

    # 提取缺陷中提到的接口路径
    url_pattern = re.compile(r"(/[a-zA-Z0-9_\-\./]+)")
    status_pattern = re.compile(r"\b([45]\d\d)\b")

    endpoint_counts = Counter()
    failure_types = Counter()

    for d in defects:
        v = d.versions.order_by("-version_no").first()
        desc = v.description if v else ""
        text = f"{d.title} {desc}"
        # 提取状态码特征
        statuses = status_pattern.findall(text)
        for s in statuses:
            if s.startswith("5"):
                failure_types["server_error_5xx"] += 1
            elif s in ("400", "422"):
                failure_types["validation_failure"] += 1
            elif s in ("401", "403"):
                failure_types["auth_permission_leak"] += 1

        # 提取关键错误词
        if re.search(r"assert|assertion|expect", text, re.I):
            failure_types["assertion_breach"] += 1
        if re.search(r"timeout|slow|p95|ms\b", text, re.I):
            failure_types["perf_breach"] += 1
        if re.search(r"sql|inject|cve|vulnerab", text, re.I):
            failure_types["security_vulnerability"] += 1

        # 匹配路径
        matches = url_pattern.findall(text)
        for m in matches:
            if len(m) > 3 and not m.endswith((".py", ".js", ".ts", ".html", ".css", ".md", ".json")):
                clean_path = m.split("?")[0].rstrip("/")
                if clean_path:
                    endpoint_counts[clean_path] += 1

    high_risk_endpoints = [
        {"path": path, "defect_count": count}
        for path, count in endpoint_counts.most_common(10)
    ]

    patterns = [
        {"type": k, "occurrences": v, "description": _describe_pattern(k)}
        for k, v in failure_types.most_common()
    ]

    return {
        "total_defects": len(defects),
        "source_distribution": dict(sources),
        "severity_distribution": dict(severities),
        "patterns": patterns,
        "high_risk_endpoints": high_risk_endpoints,
        "recommendations": _generate_recommendations(patterns, high_risk_endpoints)
    }


def _describe_pattern(pattern_type: str) -> str:
    descriptions = {
        "server_error_5xx": "服务端未捕获异常导致 5xx 崩溃（边界处理缺陷）",
        "validation_failure": "输入参数校验缺失或放行非法参数",
        "auth_permission_leak": "身份鉴权失效或垂直/水平越权漏洞",
        "assertion_breach": "业务逻辑返回与预期不符（数据一致性缺陷）",
        "perf_breach": "响应超时或延迟突破阈值",
        "security_vulnerability": "安全漏洞或高危依赖"
    }
    return descriptions.get(pattern_type, pattern_type)


def _generate_recommendations(patterns: list, high_risk: list) -> list[str]:
    recs = []
    if any(p["type"] == "server_error_5xx" for p in patterns):
        recs.append("针对历史 5xx 频发点，必须生成极端变异输入与空值边界反向用例。")
    if high_risk:
        paths = [h["path"] for h in high_risk[:3]]
        recs.append(f"重点强化接口 {', '.join(paths)} 的回归用例集。")
    if not recs:
        recs.append("保持当前回归密度，定期进行全量探索式扫描。")
    return recs


def synthesize_defensive_testcases(project, user=None, max_cases: int = 10) -> dict:
    """根据历史缺陷模式反哺生成强化防御用例。
    
    返回：
      {
        "defects_analyzed": int,
        "cases_created": list,
        "defensive_coverage_rate": float,
        "improvement_metric": str
      }
    """
    analysis = analyze_defect_patterns(project)
    if analysis["total_defects"] == 0:
        return {
            "defects_analyzed": 0,
            "cases_created": [],
            "defensive_coverage_rate": 1.0,
            "improvement_metric": "无历史缺陷需要反哺"
        }

    existing_titles = set(TestCase.objects.filter(project=project).values_list("title", flat=True))
    created_cases = []

    # 1. 针对高危路径合成防御用例
    for ep in analysis["high_risk_endpoints"][:max_cases]:
        path = ep["path"]
        subject = f"接口 POST {path}" if "create" in path or "add" in path else f"接口 GET {path}"
        scenario = "历史缺陷反哺_边界与异常输入校验"
        expect = "接口返回 4xx 友好提示，严禁 5xx 崩溃且数据层不产生脏写"
        title = compose_title(subject, scenario, expect)

        if title in existing_titles:
            continue

        steps = [
            {"action": f"向 {path} 发送缺失必填字段、非法类型与超长边界载荷", "expected": "返回 400/422 校验失败"},
            {"action": "校验数据库事务一致性", "expected": "数据未落盘，无部分写入脏数据"}
        ]

        case = create_testcase(
            project=project,
            title=title,
            kind="api",
            priority="P0",
            steps=steps,
            tags=["缺陷反哺", "历史加固", "P0防线"],
            origin="rule",
            user=user
        )
        created_cases.append({"id": case.id, "code": case.code, "title": case.title, "path": path})
        existing_titles.add(title)
        if len(created_cases) >= max_cases:
            break

    # 计算反哺前后的覆盖度
    total_endpoints = len(analysis["high_risk_endpoints"])
    feedback_cases = list(TestCase.objects.filter(project=project, origin="defect_feedback"))
    covered_endpoints = sum(
        1 for ep in analysis["high_risk_endpoints"]
        if any(ep["path"] in c.title for c in feedback_cases)
    )
    coverage_rate = round(covered_endpoints / total_endpoints, 3) if total_endpoints else 1.0

    return {
        "defects_analyzed": analysis["total_defects"],
        "patterns_identified": len(analysis["patterns"]),
        "cases_created": created_cases,
        "defensive_coverage_rate": coverage_rate,
        "improvement_metric": f"高风险缺陷端点反哺覆盖率达 {coverage_rate:.1%}"
    }
