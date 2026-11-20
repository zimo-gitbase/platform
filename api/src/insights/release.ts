/**
 * 发布判断规则（Django apps/projects/release.py::decide 的对等实现，只读、不落库）。
 *
 * 已知字段差异：Django 用 `TestCase.tags` 判「平台未适配」用例，Prisma TestCase 无 tags
 * 字段 → 该条证据与对应降级（review）规则无法计算，已从本实现移除并在文档列明。
 * 其余规则（critical/major 未关闭、数据断言失败、近 7 天失败执行、安全高危）逐条对齐。
 */
import { InsightsDb } from './db';

const CLOSED = ['closed', 'verified'];
const FAILED = ['failed', 'error'];
const RECENT_DAYS = 7;

export interface ReleaseDecision {
  verdict: 'go' | 'review' | 'block';
  reasons: string[];
}

function asArrayOfObjects(value: unknown): any[] {
  return Array.isArray(value) ? value.filter((x) => x && typeof x === 'object') : [];
}

/** decide(project, persist=False) 的只读子集：返回 {verdict, reasons}。 */
export async function decideRelease(
  db: InsightsDb, projectId: number, now: Date = new Date(),
): Promise<ReleaseDecision> {
  const since = new Date(now.getTime() - RECENT_DAYS * 24 * 3600 * 1000);

  const defects = await db.defect.findMany({
    where: { projectId }, orderBy: { id: 'asc' },
  });
  const bySeverity: Record<string, number> = {};
  for (const d of defects) {
    if (CLOSED.includes(d.status)) continue;
    bySeverity[d.severity] = (bySeverity[d.severity] ?? 0) + 1;
  }

  const recent = await db.executionResult.findMany({
    where: { createdAt: { gte: since }, testcase: { projectId } },
  });
  const failedRows = recent.filter((r) => FAILED.includes(r.status));
  const dataFailures = failedRows.filter((r) =>
    asArrayOfObjects((r.evidence ?? {}).data_checks).some((c) => !c.passed)).length;

  const totalReqs = await db.requirement.count({ where: { projectId } });
  const coveredLinks = await db.requirementCaseLink.findMany({
    where: { requirement: { projectId } },
  });
  const covered = new Set(coveredLinks.map((l) => l.requirementId)).size;
  void totalReqs;
  void covered;

  const securityRun = await db.securityRun.findFirst({
    where: { projectId }, orderBy: { createdAt: 'desc' },
  });
  const securityHigh = securityRun
    ? asArrayOfObjects(securityRun.findings).filter((f) => f.severity === 'high').length
    : 0;

  let verdict: ReleaseDecision['verdict'] = 'go';
  const reasons: string[] = [];
  if (bySeverity.critical) {
    verdict = 'block';
    reasons.push(`存在 ${bySeverity.critical} 个 critical 未关闭缺陷`);
  }
  if (dataFailures) {
    verdict = verdict !== 'go' ? 'block' : 'review';
    reasons.push(`${dataFailures} 条执行的数据库断言未通过`);
  }
  if ((bySeverity.major ?? 0) >= 3) {
    verdict = verdict === 'block' ? 'block' : 'review';
    reasons.push(`major 未关闭缺陷 ${bySeverity.major} 个（≥3）`);
  }
  if (recent.length && failedRows.length) {
    verdict = verdict === 'block' ? 'block' : 'review';
    reasons.push(`近 7 天有 ${failedRows.length} 次执行失败`);
  }
  if (securityHigh) {
    verdict = verdict === 'block' ? 'block' : 'review';
    reasons.push('最近安全扫描存在高危');
  }
  if (!reasons.length) {
    reasons.push('近 7 天无失败、无 critical/major 缺陷、无高危安全问题');
  }
  return { verdict, reasons };
}
