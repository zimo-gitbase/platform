/**
 * 效果基准（Django apps/projects/benchmark.py::historical_defect_recall 的对等实现）。
 *
 * 输出键与 Django 完全一致：definition / summary / groups / gaps / gap_total / rows。
 *
 * 已知字段差异（不改 prisma schema，见 docs/nestjs-parity.md）：
 * Prisma `Defect` 没有 `source` 字段（Django 有）。Django 的 `_group_of` 本身带
 * legacy 兜底分支（source 缺失或为 manual 时按标题前缀推断），这里**只**走该分支：
 * 分组名来自真实标题/外部 ID，不臆造来源。因此对“source=fuzz 但标题无 [接口Fuzz] 前缀”
 * 的历史缺陷，分组会落到「手工/导入」，与 Django 有差异，已在文档列明。
 */
import { round1 } from './util';

export const SOURCE_LABELS: Record<string, string> = {
  execution: '执行失败',
  fuzz: '接口 Fuzz',
  exploratory: '探索式',
  security: '安全扫描',
  perf: '性能检查',
  taskcheck: '任务检查',
  manual: '手工/导入',
};

export const DEFAULT_SOURCE = 'manual';

/** legacy 兜底：source 缺失/为 manual 时才用标题一次性推断（与 Django 同序）。 */
export const LEGACY_TITLE_PATTERNS: Array<[string, RegExp]> = [
  ['执行失败', /^用例 .*执行失败$/],
  ['接口 Fuzz', /^\[接口Fuzz\]/],
  ['探索式', /^\[探索式\]/],
  ['安全扫描', /^\[安全\]/],
  ['性能检查', /^\[性能\]/],
  ['契约/接口', /^\[(契约|接口)\]/],
  ['数据一致性', /^\[(数据|并发|幂等)\]/],
];

export function labelFor(source: string): string {
  const raw = (source || '').trim();
  return SOURCE_LABELS[raw.toLowerCase()] ?? raw;
}

export function legacyGroupOf(title: string, externalId = ''): string {
  for (const [name, pattern] of LEGACY_TITLE_PATTERNS) {
    if (pattern.test(title || '')) return name;
  }
  return externalId ? '外部导入' : '';
}

/** 优先按 Defect.source 结构化分组；Prisma 缺 source → 恒走 legacy 推断。 */
export function groupOf(defect: any): string {
  const raw = (defect?.source || '').toString().trim();
  if (raw && raw.toLowerCase() !== DEFAULT_SOURCE) return labelFor(raw);
  const legacy = legacyGroupOf(defect?.title || '', defect?.externalId || '');
  if (legacy) return legacy;
  return labelFor(DEFAULT_SOURCE);
}

/** 用例事实：是否挂了用例由调用方按缺陷展开，这里只放单条用例的可检测性。 */
export interface CaseFacts {
  code: string;
  /** 关联用例是否有可执行断言（数据/接口断言，或代码里有 assert/expect）。 */
  assertion: boolean;
  /** 关联用例是否有代码产物。 */
  artifact: boolean;
  /** 关联用例是否真正执行过。 */
  executed: boolean;
}

export interface EffectivenessResult {
  definition: string;
  summary: Record<string, number>;
  groups: any[];
  gaps: any[];
  gap_total: number;
  rows: any[];
}

export const EFFECTIVENESS_DEFINITION =
  '代理口径：关联召回=缺陷挂了用例；断言召回=关联用例有可执行断言；'
  + '可复现=用例有代码产物且执行过。真实召回需故障注入，平台不改业务代码，'
  + '因此本页用于量化\'链路+断言\'覆盖，不作为故障注入结论。';

/**
 * @param defects 按 id 升序的缺陷行（Django 无 Meta.ordering → 主键序）
 * @param caseIdsByDefect 缺陷 id → 关联用例 id 列表（按 CaseDefectLink.id 升序）
 * @param facts 用例 id → CaseFacts
 */
export function buildEffectiveness(
  defects: any[],
  caseIdsByDefect: Map<number, number[]>,
  facts: Map<number, CaseFacts>,
): EffectivenessResult {
  const groups: Record<string, any> = {};
  const rows: any[] = [];

  for (const defect of defects) {
    const g = groupOf(defect);
    const stat = groups[g] ?? (groups[g] = {
      total: 0, with_case: 0, assertion_backed: 0, executed: 0, has_artifact: 0,
    });
    stat.total += 1;

    const ids = caseIdsByDefect.get(defect.id) ?? [];
    const caseFacts = ids.map((id) => facts.get(id)).filter(Boolean) as CaseFacts[];
    const withCase = caseFacts.length > 0;
    const assertion = withCase ? caseFacts.some((c) => c.assertion) : false;
    const hasArtifact = withCase ? caseFacts.some((c) => c.artifact) : false;
    const executed = withCase ? caseFacts.some((c) => c.executed) : false;

    stat.with_case += withCase ? 1 : 0;
    stat.assertion_backed += assertion ? 1 : 0;
    stat.executed += executed ? 1 : 0;
    stat.has_artifact += hasArtifact ? 1 : 0;

    rows.push({
      id: defect.id,
      code: defect.code,
      title: defect.title,
      severity: defect.severity,
      status: defect.status,
      group: g,
      cases: caseFacts.map((c) => c.code),
      with_case: withCase,
      assertion_backed: assertion,
      has_artifact: hasArtifact,
      executed,
    });
  }

  const total = rows.length;
  const withCase = rows.filter((r) => r.with_case).length;
  const assertion = rows.filter((r) => r.assertion_backed).length;
  const executed = rows.filter((r) => r.executed).length;
  const proxy = rows.filter((r) => r.with_case && r.assertion_backed).length;

  for (const key of Object.keys(groups)) {
    const stat = groups[key];
    stat.proxy_detected = stat.assertion_backed;
    stat.proxy_recall = stat.total ? round1((stat.assertion_backed / stat.total) * 100) : 0;
  }

  const gaps = rows.filter((r) => !r.with_case || !r.assertion_backed);
  const groupRows = Object.keys(groups)
    .map((g) => ({ group: g, ...groups[g] }))
    .sort((a, b) => b.total - a.total); // Python sorted(reverse=True) 稳定 → 同分保持插入序

  return {
    definition: EFFECTIVENESS_DEFINITION,
    summary: {
      total,
      with_case: withCase,
      assertion_backed: assertion,
      executed,
      proxy_detected: proxy,
      link_rate: total ? round1((withCase / total) * 100) : 0,
      assertion_rate: total ? round1((assertion / total) * 100) : 0,
      proxy_recall: total ? round1((proxy / total) * 100) : 0,
    },
    groups: groupRows,
    gaps: gaps.slice(0, 30),
    gap_total: gaps.length,
    rows,
  };
}
