/**
 * 安全发现的 AI 分诊分析：移植 Django apps/secscan/ai_analysis.py。
 * 边界与 Django 一致：只有人工触发才调用大模型；AI 内容只写入 finding 的 ai 子对象
 * 与运行的 ai_summary/ai_model/ai_analyzed_at，绝不改写引擎原文字段，也不影响
 * 指纹/新增判定/自动建单；未配置或失败时明确返回原因，原始发现不受影响。
 */
import { Injectable } from '@nestjs/common';
import { PrismaService } from '../prisma/prisma.service';
import { LlmService } from '../common/llm';
import { pyJsonDumps } from '../codegen/text-utils';

export const MAX_FINDINGS = 25; // 单次分析上限（按严重度排序取前 N）
const SEVERITY_RANK: Record<string, number> = { high: 0, medium: 1, low: 2, info: 3 };

const SYSTEM_PROMPT = '你是资深应用安全工程师，为自动化测试平台的安全扫描结果做中文分诊分析。'
  + '读者是开发与测试人员。要求：通俗但准确，不堆术语；风险判断要结合给出的目标与位置，'
  + '不夸大、不用「可能导致严重后果」这类空话；修复步骤要具体可执行，有示例配置/代码时给出简短示例。'
  + '只输出一个 JSON 对象，不要输出任何其他文字。';

@Injectable()
export class AiAnalysisService {
  constructor(
    private readonly prisma: PrismaService,
    private readonly llm: LlmService,
  ) {}

  private payload(run: any): Array<Record<string, any>> {
    const ordered = ((run.findings as any[]) || [])
      .map((f, idx) => ({ idx, f }))
      .sort((a, b) => (SEVERITY_RANK[a.f?.severity ?? 'info'] ?? 3) - (SEVERITY_RANK[b.f?.severity ?? 'info'] ?? 3));
    return ordered.slice(0, MAX_FINDINGS).map(({ idx, f }) => ({
      index: idx,
      engine: f?.engine ?? '', rule: f?.rule ?? '',
      severity: f?.severity ?? '', title: f?.title ?? '',
      location: f?.location ?? '',
      description: String(f?.description || '').slice(0, 600),
      engine_solution: String(f?.solution || '').slice(0, 400),
      evidence: String(f?.evidence || '').slice(0, 300),
    }));
  }

  /** 对一次已完成扫描运行做 AI 分析。返回 {ok, message, analyzed?}（与 Django 对等）。 */
  async analyzeRun(run: any): Promise<{ ok: boolean; message: string; analyzed?: number }> {
    if (run.status !== 'completed') {
      return { ok: false, message: '只有已完成的扫描运行可以做 AI 分析' };
    }
    const findings: any[] = (run.findings as any[]) || [];
    if (!findings.length) {
      return { ok: false, message: '本次扫描没有发现，无需分析' };
    }
    if (!this.llm.configured()) {
      return { ok: false, message: '大模型未配置（MAGPIE_API_BASE / MAGPIE_API_KEY），AI 分析不可用；引擎原始发现不受影响' };
    }
    const project = await this.prisma.project.findUnique({ where: { id: run.projectId } });
    const items = this.payload(run);
    const userPrompt = `项目：${project?.name ?? ''}\n扫描引擎：${run.engine}\n扫描目标：${run.target}\n`
      + `发现共 ${findings.length} 条，本次分析其中 ${items.length} 条（按严重度排序）。\n\n`
      + '发现列表（JSON）：\n' + pyJsonDumps(items) + '\n\n'
      + '请输出 JSON，结构为：\n'
      + '{"summary": "对整批发现的整体研判，2-4 句中文：主要风险面、最该先处理什么", '
      + '"items": [{"index": 0, '
      + '"explain": "通俗解释：这个问题到底是什么", '
      + '"risk": "结合该目标/位置的实际风险与可利用性判断", '
      + '"fix": "具体修复步骤，可带简短的配置或代码示例", '
      + '"priority": "高|中|低（修复优先度）", '
      + '"false_positive": "是否可能误报、如何人工确认，一句话；不像误报就写无"}]}\n'
      + 'items 必须覆盖上面每一个 index。';
    const result = await this.llm.chatJson(SYSTEM_PROMPT, userPrompt, 180);
    if (!result || typeof result !== 'object' || !Array.isArray(result.items)) {
      return { ok: false, message: '大模型调用失败或返回格式不可解析，请稍后重试；原始发现不受影响' };
    }
    const byIndex = new Map<number, any>();
    for (const it of result.items) {
      if (it && typeof it === 'object' && Number.isInteger(it.index)) byIndex.set(it.index, it);
    }
    const newFindings = findings.map((f) => ({ ...f }));
    let analyzed = 0;
    newFindings.forEach((f, idx) => {
      const it = byIndex.get(idx);
      if (!it) return;
      f.ai = {
        explain: String(it.explain ?? '').slice(0, 2000),
        risk: String(it.risk ?? '').slice(0, 2000),
        fix: String(it.fix ?? '').slice(0, 4000),
        priority: String(it.priority ?? '').slice(0, 10),
        false_positive: String(it.false_positive ?? '').slice(0, 500),
      };
      analyzed += 1;
    });
    if (analyzed === 0) {
      return { ok: false, message: '大模型未返回任何条目的分析，请稍后重试' };
    }
    const aiSummary = String(result.summary ?? '').slice(0, 2000);
    const aiModel = (await this.llm.resolveModel()) || '';
    const aiAnalyzedAt = new Date();
    await this.prisma.securityRun.update({
      where: { id: run.id },
      data: { findings: newFindings, aiSummary, aiModel, aiAnalyzedAt },
    });
    const skipped = findings.length - items.length;
    let message = `AI 分析完成：已分析 ${analyzed} 条发现`;
    if (skipped > 0) {
      message += `（发现总数 ${findings.length}，本次按严重度只取前 ${MAX_FINDINGS} 条，其余 ${skipped} 条未分析）`;
    }
    return { ok: true, message, analyzed };
  }
}
