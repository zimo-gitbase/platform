import { Injectable } from '@nestjs/common';
import { PrismaService } from '../prisma/prisma.service';

/**
 * Flaky 检测与隔离（移植 Django apps/executions/flaky.py，静态域方案 C）：
 * 用已有执行历史识别不稳定用例。
 *
 * 定义（Google 口径）：同一用例、同一用例版本、同一代码版本下，
 * 既出现过 passed 又出现过 failed，即结果发生「翻转」——不是产品回归也不是稳定通过。
 * 治理红线：只打标与隔离（失败时不自动建 BUG、不拦计划），绝不自动把失败改判为通过；
 * 隔离不是删除，用例仍照常执行、结果照实记录。
 */

export interface FlakyGroup {
  testcase_version: number;
  code_version: number | null;
  passed: number;
  failed: number;
}

export interface FlakyEntry {
  testcase_id: number;
  code: string;
  title: string;
  groups: FlakyGroup[];
  passed: number;
  failed: number;
  flip_rate: number;
}

/** Python round() 的银行家舍入（half-to-even），与 Django 侧数值保持一致。 */
export function pyRound(value: number, digits: number): number {
  const f = 10 ** digits;
  const x = value * f;
  const floor = Math.floor(x);
  const diff = x - floor;
  let r: number;
  if (diff > 0.5) r = floor + 1;
  else if (diff < 0.5) r = floor;
  else r = floor % 2 === 0 ? floor : floor + 1;
  return r / f;
}

@Injectable()
export class FlakyService {
  constructor(private readonly prisma: PrismaService) {}

  /** 返回项目内被判定 flaky 的用例列表（含翻转证据）。 */
  async computeFlaky(projectId: number): Promise<FlakyEntry[]> {
    const groups = new Map<string, { passed: number; failed: number }>();
    const caseInfo = new Map<number, { code: string; title: string }>();
    const results = await this.prisma.executionResult.findMany({
      where: { run: { plan: { projectId } }, status: { not: 'skipped' } },
      include: { testcase: { select: { code: true, title: true } } },
      orderBy: [{ createdAt: 'asc' }, { id: 'asc' }],
    });
    for (const r of results) {
      const key = `${r.testcaseId}|${r.testcaseVersion}|${r.codeVersion}`;
      if (r.status === 'passed' || r.status === 'failed') {
        const g = groups.get(key) ?? { passed: 0, failed: 0 };
        g[r.status] += 1;
        groups.set(key, g);
      }
      caseInfo.set(r.testcaseId, { code: r.testcase.code, title: r.testcase.title });
    }
    const flaky = new Map<number, FlakyEntry>();
    for (const [key, counts] of groups) {
      if (counts.passed && counts.failed) {
        const [caseIdRaw, tcVerRaw, codeVerRaw] = key.split('|');
        const caseId = Number(caseIdRaw);
        const entry = flaky.get(caseId) ?? {
          testcase_id: caseId, ...(caseInfo.get(caseId) as { code: string; title: string }),
          groups: [] as FlakyGroup[], passed: 0, failed: 0, flip_rate: 0,
        };
        entry.groups.push({
          testcase_version: Number(tcVerRaw),
          code_version: codeVerRaw === 'null' ? null : Number(codeVerRaw),
          passed: counts.passed, failed: counts.failed,
        });
        entry.passed += counts.passed;
        entry.failed += counts.failed;
        flaky.set(caseId, entry);
      }
    }
    const entries = [...flaky.values()];
    for (const entry of entries) {
      const total = entry.passed + entry.failed;
      entry.flip_rate = total ? pyRound(Math.min(entry.passed, entry.failed) / total, 4) : 0;
    }
    return entries.sort((a, b) => b.flip_rate - a.flip_rate);
  }

  async flakyCaseIds(projectId: number): Promise<Set<number>> {
    const entries = await this.computeFlaky(projectId);
    return new Set(entries.map((e) => e.testcase_id));
  }
}
