/**
 * 全流程测试报告：Markdown 与 HTML 两种渲染，内容同源（reportData 组装）。
 * 移植 Django apps/pipeline/report.py；与 Django 版差异仅在数据访问改为
 * 显式传入 PrismaService 且函数为 async（Django 是同步 ORM）。
 */
import { PrismaService } from '../prisma/prisma.service';
import { VERDICT_LABEL, pyTruthy, pyStr } from './pipeline.service';
import { pyFloatStr } from '../perf/perf.service';

function collectedDefectCodes(run: any): string[] {
  const summary = run.summary ?? {};
  const codes: string[] = [];
  const ex = summary.execute_plan ?? {};
  codes.push(...(ex.defect_codes ?? []));
  const sec = summary.security ?? {};
  codes.push(...(sec.defect_codes ?? []));
  const fz = summary.fuzz ?? {};
  codes.push(...(fz.defect_codes ?? []));
  const perf = summary.perf ?? {};
  if (perf.defect_code) codes.push(perf.defect_code);
  return codes;
}

/** Python isoformat(sep=" ", timespec="seconds")：空格分隔、带 +00:00。 */
function fmtDateTime(d: any): string {
  if (!d) return '-';
  return new Date(d).toISOString().replace('T', ' ').slice(0, 19) + '+00:00';
}

/** Python str(v)：缺失（undefined）由调用方给默认值；整数走 String、其余走 pyStr。 */
function intStr(v: any): string {
  return v === undefined || v === null ? String(v) : String(v);
}

export async function reportData(prisma: PrismaService, run: any): Promise<Record<string, any>> {
  const summary = run.summary ?? {};
  // 本轮新建缺陷：以 summary 收集到的 code 为主，再并上运行时间窗内新建的缺陷
  const codes = new Set<string>(collectedDefectCodes(run));
  if (run.startedAt) {
    const end = run.finishedAt ?? run.updatedAt;
    const windowRows = await prisma.defect.findMany({
      where: {
        projectId: run.projectId,
        createdAt: { gte: new Date(run.startedAt), lte: new Date(end) },
      },
      select: { code: true },
    });
    for (const r of windowRows) codes.add(r.code);
  }
  let defects: Array<Record<string, any>> = [];
  if (codes.size) {
    const rows = await prisma.defect.findMany({
      where: { projectId: run.projectId, code: { in: [...codes] } },
      orderBy: { code: 'asc' },
    });
    defects = rows.map((d) => ({
      code: d.code, title: d.title, severity: d.severity, status: d.status,
    }));
  }
  const metrics: Array<[string, string]> = [];
  const prep = summary.prepare_cases ?? {};
  if (pyTruthy(prep)) {
    metrics.push(['需求总数', intStr(prep.requirements ?? '-')]);
    metrics.push(['用例总数', intStr(prep.cases ?? '-')]);
    metrics.push(['本轮新生成用例', intStr(prep.generated ?? 0)]);
  }
  const ex = summary.execute_plan ?? {};
  if (pyTruthy(ex)) {
    metrics.push(['执行用例', `${ex.passed ?? 0}/${ex.total ?? 0} 通过，失败 ${ex.failed ?? 0}，跳过 ${ex.skipped ?? 0}`]);
    metrics.push(['执行通过率', ex.pass_rate === undefined ? '-' : pyFloatStr(ex.pass_rate)]);
  }
  const fz = summary.fuzz ?? {};
  if (pyTruthy(fz)) {
    metrics.push(['Fuzz 属性用例', `${fz.tests ?? 0} 个，失败项 ${fz.failures ?? 0}`]);
  }
  const sec = summary.security ?? {};
  if (pyTruthy(sec)) {
    metrics.push(['安全新增高危', intStr(sec.new_high ?? 0)]);
    metrics.push(['安全新增中危', intStr(sec.new_medium ?? 0)]);
  }
  const perf = summary.perf ?? {};
  if (pyTruthy(perf)) {
    const p95 = perf.p95_ms === undefined ? '-' : pyStr(perf.p95_ms);
    metrics.push(['性能 p95', `${p95} ms（状态 ${perf.status ?? '-'}）`]);
  }
  const ch = summary.chaos ?? {};
  if (pyTruthy(ch)) {
    metrics.push(['故障演练', String(ch.status ?? '-')]);
  }
  metrics.push(['本轮新建缺陷', String(defects.length)]);
  return {
    project_name: run.project?.name ?? '',
    run_name: run.name,
    status: run.status,
    verdict: run.verdict,
    verdict_label: VERDICT_LABEL[run.verdict] ?? '未定',
    reasons: (summary.verdict_reasons ?? []).map((r: any) => String(r)),
    started_at: fmtDateTime(run.startedAt),
    finished_at: fmtDateTime(run.finishedAt),
    metrics,
    stages: run.stages ?? [],
    defects,
    brief: run.aiBrief ?? '',
  };
}

function stageSummaryText(stage: any): string {
  const s = stage.summary ?? {};
  if (!pyTruthy(s)) return stage.note ? stage.note : '-';
  const parts: string[] = [];
  for (const [k, v] of Object.entries(s)) {
    if (v !== null && typeof v === 'object') continue;
    parts.push(`${k}=${v === null ? 'None' : typeof v === 'boolean' ? (v ? 'True' : 'False') : String(v)}`);
  }
  let text = parts.length ? parts.join('，') : '-';
  if (stage.note) text += `（${stage.note}）`;
  return text;
}

export async function buildReportMd(prisma: PrismaService, run: any): Promise<string> {
  const d = await reportData(prisma, run);
  const lines = [`# 全流程测试报告 — ${d.project_name} · ${d.run_name}`, ''];
  lines.push(`- 运行状态：${d.status}`);
  lines.push(`- 开始：${d.started_at}　结束：${d.finished_at}`);
  lines.push('');
  lines.push('## 结论');
  lines.push('');
  lines.push(`**${d.verdict_label}**（${d.verdict || '-'}）`);
  if (d.reasons.length) {
    lines.push('');
    lines.push('裁决依据：');
    for (const r of d.reasons) lines.push(`- ${r}`);
  }
  lines.push('');
  lines.push('## 关键指标');
  lines.push('');
  lines.push('| 指标 | 值 |');
  lines.push('|---|---|');
  for (const [k, v] of d.metrics) lines.push(`| ${k} | ${v} |`);
  lines.push('');
  lines.push('## 阶段明细');
  lines.push('');
  lines.push('| 阶段 | 状态 | 摘要 |');
  lines.push('|---|---|---|');
  for (const st of d.stages) {
    lines.push(`| ${st.name ?? ''} | ${st.status ?? ''} | ${stageSummaryText(st)} |`);
  }
  lines.push('');
  lines.push('## 本轮新建缺陷');
  lines.push('');
  if (d.defects.length) {
    lines.push('| 编号 | 标题 | 严重程度 | 状态 |');
    lines.push('|---|---|---|---|');
    for (const dfc of d.defects) {
      lines.push(`| ${dfc.code} | ${dfc.title} | ${dfc.severity} | ${dfc.status} |`);
    }
  } else {
    lines.push('无');
  }
  lines.push('');
  lines.push('## AI 测试主管简报');
  lines.push('');
  lines.push(d.brief || '（未生成）');
  lines.push('');
  return lines.join('\n');
}

/** Python html.escape：& < > " ' 全转义（' → &#x27;）。 */
function e(v: any): string {
  return String(v)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#x27;');
}

export async function buildReportHtml(prisma: PrismaService, run: any): Promise<string> {
  const d = await reportData(prisma, run);
  const verdictClass = ({ pass: 'pass', conditional: 'conditional', fail: 'fail' } as Record<string, string>)[d.verdict] ?? '';
  const reasonsHtml = d.reasons.map((r: string) => `<li>${e(r)}</li>`).join('') || '<li>-</li>';
  const metricsHtml = d.metrics.map(([k, v]: [string, string]) => `<tr><td>${e(k)}</td><td>${e(v)}</td></tr>`).join('');
  const stagesHtml = d.stages.map((st: any) =>
    `<tr><td>${e(String(st.name ?? ''))}</td><td>${e(String(st.status ?? ''))}</td>`
    + `<td>${e(stageSummaryText(st))}</td></tr>`).join('');
  let defectsHtml: string;
  if (d.defects.length) {
    defectsHtml = '<table><tr><th>编号</th><th>标题</th><th>严重程度</th><th>状态</th></tr>' + d.defects.map((dfc: any) =>
      `<tr><td>${e(dfc.code)}</td><td>${e(dfc.title)}</td>`
      + `<td>${e(dfc.severity)}</td><td>${e(dfc.status)}</td></tr>`).join('') + '</table>';
  } else {
    defectsHtml = '<p>无</p>';
  }
  const briefHtml = e(d.brief || '（未生成）').replace(/\n/g, '<br>');
  return `<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<title>全流程测试报告 — ${e(d.project_name)}</title>
<style>
body { font-family: -apple-system, "PingFang SC", "Microsoft YaHei", sans-serif; margin: 32px auto; max-width: 880px; color: #1f2329; padding: 0 16px; }
h1 { font-size: 22px; } h2 { font-size: 17px; margin-top: 28px; border-bottom: 1px solid #e5e6eb; padding-bottom: 6px; }
table { border-collapse: collapse; width: 100%; margin: 8px 0; }
th, td { border: 1px solid #e5e6eb; padding: 6px 10px; text-align: left; font-size: 14px; }
th { background: #f2f3f5; }
.verdict { font-size: 18px; font-weight: 700; padding: 10px 14px; border-radius: 6px; background: #f2f3f5; }
.verdict.pass { background: #e8f7ee; color: #0a7d33; }
.verdict.conditional { background: #fff7e8; color: #a35b00; }
.verdict.fail { background: #fdeeee; color: #b3261e; }
.brief { background: #f7f8fa; border-radius: 6px; padding: 14px 16px; line-height: 1.7; font-size: 14px; }
.meta { color: #646a73; font-size: 13px; }
@media print { body { margin: 0; } }
</style></head><body>
<h1>全流程测试报告 — ${e(d.project_name)} · ${e(d.run_name)}</h1>
<p class="meta">运行状态：${e(d.status)}　开始：${e(d.started_at)}　结束：${e(d.finished_at)}</p>
<h2>结论</h2>
<p class="verdict ${verdictClass}">${e(d.verdict_label)}（${e(d.verdict || '-')}）</p>
<p>裁决依据：</p><ul>${reasonsHtml}</ul>
<h2>关键指标</h2>
<table><tr><th>指标</th><th>值</th></tr>${metricsHtml}</table>
<h2>阶段明细</h2>
<table><tr><th>阶段</th><th>状态</th><th>摘要</th></tr>${stagesHtml}</table>
<h2>本轮新建缺陷</h2>
${defectsHtml}
<h2>AI 测试主管简报</h2>
<div class="brief">${briefHtml}</div>
</body></html>`;
}
