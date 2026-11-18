"""全流程测试报告：Markdown 与 HTML 两种渲染，内容同源（_report_data 组装）。"""
from __future__ import annotations

import html

from .models import PipelineRun
from .services import VERDICT_LABEL


def _collected_defect_codes(run: PipelineRun) -> list[str]:
    summary = run.summary or {}
    codes: list[str] = []
    ex = summary.get("execute_plan") or {}
    codes += list(ex.get("defect_codes") or [])
    sec = summary.get("security") or {}
    codes += list(sec.get("defect_codes") or [])
    fz = summary.get("fuzz") or {}
    codes += list(fz.get("defect_codes") or [])
    perf = summary.get("perf") or {}
    if perf.get("defect_code"):
        codes.append(perf["defect_code"])
    return codes


def _report_data(run: PipelineRun) -> dict:
    from apps.defects.models import Defect
    summary = run.summary or {}
    # 本轮新建缺陷：以 summary 收集到的 code 为主，再并上运行时间窗内新建的缺陷
    codes = set(_collected_defect_codes(run))
    if run.started_at:
        end = run.finished_at or run.updated_at
        window = Defect.objects.filter(project=run.project, created_at__gte=run.started_at,
                                       created_at__lte=end)
        codes |= set(window.values_list("code", flat=True))
    defects = []
    if codes:
        defects = [{"code": d.code, "title": d.title, "severity": d.severity, "status": d.status}
                   for d in Defect.objects.filter(project=run.project, code__in=codes).order_by("code")]
    metrics: list[tuple[str, str]] = []
    prep = summary.get("prepare_cases") or {}
    if prep:
        metrics.append(("需求总数", str(prep.get("requirements", "-"))))
        metrics.append(("用例总数", str(prep.get("cases", "-"))))
        metrics.append(("本轮新生成用例", str(prep.get("generated", 0))))
    ex = summary.get("execute_plan") or {}
    if ex:
        metrics.append(("执行用例", f"{ex.get('passed', 0)}/{ex.get('total', 0)} 通过，"
                                    f"失败 {ex.get('failed', 0)}，跳过 {ex.get('skipped', 0)}"))
        metrics.append(("执行通过率", str(ex.get("pass_rate", "-"))))
    fz = summary.get("fuzz") or {}
    if fz:
        metrics.append(("Fuzz 属性用例", f"{fz.get('tests', 0)} 个，失败项 {fz.get('failures', 0)}"))
    sec = summary.get("security") or {}
    if sec:
        metrics.append(("安全新增高危", str(sec.get("new_high", 0))))
        metrics.append(("安全新增中危", str(sec.get("new_medium", 0))))
    perf = summary.get("perf") or {}
    if perf:
        metrics.append(("性能 p95", f"{perf.get('p95_ms', '-')} ms（状态 {perf.get('status', '-')}）"))
    ch = summary.get("chaos") or {}
    if ch:
        metrics.append(("故障演练", str(ch.get("status", "-"))))
    metrics.append(("本轮新建缺陷", str(len(defects))))
    return {
        "project_name": run.project.name,
        "run_name": run.name,
        "status": run.status,
        "verdict": run.verdict,
        "verdict_label": VERDICT_LABEL.get(run.verdict, "未定"),
        "reasons": [str(r) for r in (summary.get("verdict_reasons") or [])],
        "started_at": run.started_at.isoformat(sep=" ", timespec="seconds") if run.started_at else "-",
        "finished_at": run.finished_at.isoformat(sep=" ", timespec="seconds") if run.finished_at else "-",
        "metrics": metrics,
        "stages": run.stages or [],
        "defects": defects,
        "brief": run.ai_brief or "",
    }


def _stage_summary_text(stage: dict) -> str:
    s = stage.get("summary") or {}
    if not s:
        return stage.get("note", "") or "-"
    parts = []
    for k, v in s.items():
        if isinstance(v, (dict, list)):
            continue
        parts.append(f"{k}={v}")
    text = "，".join(parts) if parts else "-"
    if stage.get("note"):
        text += f"（{stage['note']}）"
    return text


def build_report_md(run: PipelineRun) -> str:
    d = _report_data(run)
    lines = [f"# 全流程测试报告 — {d['project_name']} · {d['run_name']}", ""]
    lines.append(f"- 运行状态：{d['status']}")
    lines.append(f"- 开始：{d['started_at']}　结束：{d['finished_at']}")
    lines.append("")
    lines.append("## 结论")
    lines.append("")
    lines.append(f"**{d['verdict_label']}**（{d['verdict'] or '-'}）")
    if d["reasons"]:
        lines.append("")
        lines.append("裁决依据：")
        for r in d["reasons"]:
            lines.append(f"- {r}")
    lines.append("")
    lines.append("## 关键指标")
    lines.append("")
    lines.append("| 指标 | 值 |")
    lines.append("|---|---|")
    for k, v in d["metrics"]:
        lines.append(f"| {k} | {v} |")
    lines.append("")
    lines.append("## 阶段明细")
    lines.append("")
    lines.append("| 阶段 | 状态 | 摘要 |")
    lines.append("|---|---|---|")
    for st in d["stages"]:
        lines.append(f"| {st.get('name', '')} | {st.get('status', '')} | {_stage_summary_text(st)} |")
    lines.append("")
    lines.append("## 本轮新建缺陷")
    lines.append("")
    if d["defects"]:
        lines.append("| 编号 | 标题 | 严重程度 | 状态 |")
        lines.append("|---|---|---|---|")
        for dfc in d["defects"]:
            lines.append(f"| {dfc['code']} | {dfc['title']} | {dfc['severity']} | {dfc['status']} |")
    else:
        lines.append("无")
    lines.append("")
    lines.append("## AI 测试主管简报")
    lines.append("")
    lines.append(d["brief"] or "（未生成）")
    lines.append("")
    return "\n".join(lines)


def build_report_html(run: PipelineRun) -> str:
    d = _report_data(run)
    e = html.escape
    verdict_class = {"pass": "pass", "conditional": "conditional", "fail": "fail"}.get(d["verdict"], "")
    reasons_html = "".join(f"<li>{e(r)}</li>" for r in d["reasons"]) or "<li>-</li>"
    metrics_html = "".join(f"<tr><td>{e(k)}</td><td>{e(v)}</td></tr>" for k, v in d["metrics"])
    stages_html = "".join(
        f"<tr><td>{e(str(st.get('name', '')))}</td><td>{e(str(st.get('status', '')))}</td>"
        f"<td>{e(_stage_summary_text(st))}</td></tr>" for st in d["stages"])
    if d["defects"]:
        defects_html = ("<table><tr><th>编号</th><th>标题</th><th>严重程度</th><th>状态</th></tr>" + "".join(
            f"<tr><td>{e(dfc['code'])}</td><td>{e(dfc['title'])}</td>"
            f"<td>{e(dfc['severity'])}</td><td>{e(dfc['status'])}</td></tr>"
            for dfc in d["defects"]) + "</table>")
    else:
        defects_html = "<p>无</p>"
    brief_html = e(d["brief"] or "（未生成）").replace("\n", "<br>")
    return f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<title>全流程测试报告 — {e(d['project_name'])}</title>
<style>
body {{ font-family: -apple-system, "PingFang SC", "Microsoft YaHei", sans-serif; margin: 32px auto; max-width: 880px; color: #1f2329; padding: 0 16px; }}
h1 {{ font-size: 22px; }} h2 {{ font-size: 17px; margin-top: 28px; border-bottom: 1px solid #e5e6eb; padding-bottom: 6px; }}
table {{ border-collapse: collapse; width: 100%; margin: 8px 0; }}
th, td {{ border: 1px solid #e5e6eb; padding: 6px 10px; text-align: left; font-size: 14px; }}
th {{ background: #f2f3f5; }}
.verdict {{ font-size: 18px; font-weight: 700; padding: 10px 14px; border-radius: 6px; background: #f2f3f5; }}
.verdict.pass {{ background: #e8f7ee; color: #0a7d33; }}
.verdict.conditional {{ background: #fff7e8; color: #a35b00; }}
.verdict.fail {{ background: #fdeeee; color: #b3261e; }}
.brief {{ background: #f7f8fa; border-radius: 6px; padding: 14px 16px; line-height: 1.7; font-size: 14px; }}
.meta {{ color: #646a73; font-size: 13px; }}
@media print {{ body {{ margin: 0; }} }}
</style></head><body>
<h1>全流程测试报告 — {e(d['project_name'])} · {e(d['run_name'])}</h1>
<p class="meta">运行状态：{e(d['status'])}　开始：{e(d['started_at'])}　结束：{e(d['finished_at'])}</p>
<h2>结论</h2>
<p class="verdict {verdict_class}">{e(d['verdict_label'])}（{e(d['verdict'] or '-')}）</p>
<p>裁决依据：</p><ul>{reasons_html}</ul>
<h2>关键指标</h2>
<table><tr><th>指标</th><th>值</th></tr>{metrics_html}</table>
<h2>阶段明细</h2>
<table><tr><th>阶段</th><th>状态</th><th>摘要</th></tr>{stages_html}</table>
<h2>本轮新建缺陷</h2>
{defects_html}
<h2>AI 测试主管简报</h2>
<div class="brief">{brief_html}</div>
</body></html>"""
