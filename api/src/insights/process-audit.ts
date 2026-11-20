/**
 * ISO/IEC/IEEE 29119 过程审计（Django apps/projects/standards.py::process_audit 的对等实现）。
 *
 * 输出键与 Django 完全一致：standard / rows / summary / note。
 * 状态来自真实数据；缺证据就写缺，不粉饰。
 *
 * 已知字段差异（不改 prisma schema，见 docs/nestjs-parity.md）：
 * - `ProjectKnowledge` 未进 schema → 「测试计划」条款按「未构建知识库」判 missing；
 * - `CaseReview` 未进 schema → 评审数恒 0，条款落 missing（与 Django 零评审时一致）；
 * - `TestLevelRun` 未进 schema → 单元/集成 JUnit 证据串固定为「未导入（缺口）」；
 * - Django 的 report.risks 含 `TestCase.tags` 派生的两条规则，Prisma 无 tags →
 *   风险证据只保留安全高危一条（来自 SecurityRun.findings，字段齐全）。
 */
import { TestLevelRunFacts } from './test-plan';

export const PROCESS_AUDIT_STANDARD = 'ISO/IEC/IEEE 29119（过程审计）';

export interface ProcessAuditInput {
  /** 是否存在知识库快照（Prisma 无 ProjectKnowledge → false）。 */
  hasKnowledge: boolean;
  executions: number;
  testcases: number;
  defects: number;
  /** CaseReview 计数（Prisma 无该模型 → 0）。 */
  reviews: number;
  /** 报告风险项（当前只有安全高危一条可算）。 */
  risks: string[];
  unitRun?: TestLevelRunFacts | null;
  integrationRun?: TestLevelRunFacts | null;
}

function levelEvidence(unitRun?: TestLevelRunFacts | null, integrationRun?: TestLevelRunFacts | null): string {
  const runs: Array<[string, string, TestLevelRunFacts]> = [];
  if (unitRun) runs.push(['unit', '单元', unitRun]);
  if (integrationRun) runs.push(['integration', '集成', integrationRun]);
  if (!runs.length) return '；单元/集成测试级别：未导入 JUnit 报告（缺口）';
  return '；单元/集成测试级别：已导入 JUnit（'
    + runs.map(([, label, run]) => `${label} ${run.total} 条，通过 ${run.passed}/失败 ${run.failed}`).join('、')
    + '）';
}

export function buildProcessAudit(input: ProcessAuditInput): any {
  const unitRun = input.unitRun ?? null;
  const integrationRun = input.integrationRun ?? null;
  const execs = input.executions;
  const levelRuns = Boolean(unitRun || integrationRun);
  const levelText = levelEvidence(unitRun, integrationRun);

  const checks: Array<[string, string, string, string]> = [
    ['组织级测试过程', '测试方针与目标', 'supported',
      '概念图纸 v1.2 定义目标/硬约束/验收；门禁可配置'],
    ['测试管理过程', '测试计划', input.hasKnowledge ? 'supported' : 'missing',
      input.hasKnowledge ? '自动生成 ISO 29119-3 测试计划（含入口/出口准则）' : '未构建知识库，无法生成计划'],
    ['测试管理过程', '监控与控制', execs ? 'supported' : 'partial',
      execs ? `执行 ${execs} 次；调度器心跳/门禁/趋势可查` : '尚未执行，监控无数据'],
    ['测试管理过程', '风险与决策', input.risks.length ? 'supported' : 'partial',
      '风险排序 + 发布判断 + 门禁'],
    ['动态测试过程', '测试设计与实现', input.testcases ? 'supported' : 'missing',
      input.testcases ? `用例 ${input.testcases} 条；自动断言/探索式/高阶场景` : '无用例'],
    ['动态测试过程', '测试环境', 'partial',
      '环境页可检测/指南；真实设备与 broker 未全部实测（未完成任务 1/2）'],
    ['动态测试过程', '测试执行',
      execs ? 'supported' : (levelRuns ? 'partial' : 'missing'),
      (execs ? `${execs} 次执行，证据可回查` : '未执行') + levelText],
    ['动态测试过程', '事件（缺陷）管理', input.defects ? 'partial' : 'missing',
      `${input.defects} 条缺陷；自动建单/去重/归因，外部系统同步未做（#18）`],
    ['测试报告过程', '报告与沟通', 'supported',
      'ISO 29119 报告（JSON/Markdown）可下载'],
    ['测试结束过程', '结束与归档', 'partial',
      '报告/证据保留；备份与恢复演练未做（#16）'],
    ['过程改进', '评审与反哺', input.reviews ? 'partial' : 'missing',
      input.reviews ? `评审 ${input.reviews} 次；AI 质量趋势有，但无正式过程审计记录` : '无用例评审记录'],
  ];

  const rows = checks.map(([clause, item, status, evidence]) => ({ clause, item, status, evidence }));
  const summary: Record<string, number> = {
    supported: rows.filter((r) => r.status === 'supported').length,
    partial: rows.filter((r) => r.status === 'partial').length,
    missing: rows.filter((r) => r.status === 'missing').length,
    total: rows.length,
  };

  return {
    standard: PROCESS_AUDIT_STANDARD,
    rows,
    summary,
    note: '状态来自平台真实数据；partial/missing 即缺口，不粉饰。',
  };
}
