import { Injectable } from '@nestjs/common';
import type { Project, TestPlan, User } from '@prisma/client';
import { PrismaService } from '../prisma/prisma.service';
import { DefectsService } from '../defects/defects.service';
import { evidenceOf, runArtifactCode } from './code-runner';
import { FlakyService } from './flaky';

/**
 * 测试计划编排与批量执行、定时回归调度
 * （移植 Django apps/executions/plans.py）：
 * 冻结用例/代码版本快照，顺序执行，失败自动建 BUG（Flaky 隔离除外）。
 */

export interface PlanSnapshotCase {
  testcase_id: number;
  code: string;
  testcase_version: number;
  code_version: number | null;
}

export interface MatrixConfig { browsers?: string[]; devices?: string[] }

export function computeNextRun(
  plan: { scheduleType: string; scheduleTime: string; intervalHours: number },
  fromDt: Date = new Date(),
): Date {
  /** 按计划配置算下一次运行时间（UTC，与 Django timezone.now() 口径一致）。 */
  if (plan.scheduleType === 'interval') {
    return new Date(fromDt.getTime() + Math.max(1, plan.intervalHours) * 3600_000);
  }
  let hh = 2;
  let mm = 0;
  try {
    const parts = String(plan.scheduleTime).split(':');
    const parsedH = parseInt(parts[0], 10);
    const parsedM = parseInt(parts[1], 10);
    if (Number.isNaN(parsedH) || Number.isNaN(parsedM)) throw new Error('invalid');
    hh = parsedH;
    mm = parsedM;
  } catch {
    hh = 2;
    mm = 0;
  }
  const candidate = new Date(fromDt);
  candidate.setUTCHours(hh, mm, 0, 0);
  if (candidate.getTime() <= fromDt.getTime()) {
    candidate.setUTCDate(candidate.getUTCDate() + 1);
  }
  return candidate;
}

export function planScheduleDict(plan: TestPlan): Record<string, unknown> {
  return {
    schedule_enabled: plan.scheduleEnabled,
    schedule_type: plan.scheduleType,
    schedule_time: plan.scheduleTime,
    interval_hours: plan.intervalHours,
    schedule_base_url: plan.scheduleBaseUrl,
    last_run_at: plan.lastRunAt ? plan.lastRunAt.toISOString() : null,
    next_run_at: plan.nextRunAt ? plan.nextRunAt.toISOString() : null,
  };
}

@Injectable()
export class PlansService {
  constructor(
    private readonly prisma: PrismaService,
    private readonly defects: DefectsService,
    private readonly flaky: FlakyService,
  ) {}

  async createPlan(project: Project, name: string, testcaseIds: number[]): Promise<TestPlan> {
    const cases = await this.prisma.testCase.findMany({
      where: { projectId: project.id, id: { in: testcaseIds } },
      orderBy: { id: 'asc' },
    });
    const snapshot: { cases: PlanSnapshotCase[] } = { cases: [] };
    for (const tc of cases) {
      const artifact = await this.prisma.testCodeArtifact.findFirst({
        where: { testcaseId: tc.id }, orderBy: { id: 'asc' },
      });
      snapshot.cases.push({
        testcase_id: tc.id, code: tc.code,
        testcase_version: tc.currentVersion,
        code_version: artifact ? artifact.currentVersion : null,
      });
    }
    return this.prisma.testPlan.create({ data: { projectId: project.id, name, snapshot: snapshot as any } });
  }

  async requirementRefs(testcaseId: number): Promise<Array<{ code: string; version: number }>> {
    const links = await this.prisma.requirementCaseLink.findMany({
      where: { testcaseId }, orderBy: { id: 'asc' },
      include: { requirement: { select: { code: true } } },
    });
    return links.map((l) => ({ code: l.requirement.code, version: l.requirementVersion }));
  }

  async runPlan(
    plan: TestPlan,
    options: { baseUrl?: string; user?: User | null; matrix?: MatrixConfig | null } = {},
  ): Promise<Record<string, unknown>> {
    const baseUrl = options.baseUrl ?? '';
    const user = options.user ?? null;
    const matrix = options.matrix ?? null;
    const flakyIds = await this.flaky.flakyCaseIds(plan.projectId); // 以本次计划执行之前的历史判定
    const run = await this.prisma.executionRun.create({
      data: { planId: plan.id, status: 'running', environment: 'plan' },
    });
    const summary: Record<string, any> = {
      run_id: run.id, total: 0, passed: 0, failed: 0, skipped: 0, details: [] as Array<Record<string, unknown>>,
    };
    const snapshot = (plan.snapshot ?? {}) as { cases?: PlanSnapshotCase[] };
    for (const item of snapshot.cases ?? []) {
      const tc = await this.prisma.testCase.findUnique({ where: { id: item.testcase_id } });
      if (!tc) throw new Error(`计划快照中的用例 ${item.testcase_id} 不存在`);
      const artifact = await this.prisma.testCodeArtifact.findFirst({
        where: { testcaseId: tc.id }, orderBy: { id: 'asc' },
      });
      summary.total += 1;
      if (!artifact) {
        summary.skipped += 1;
        summary.details.push({ code: tc.code, status: 'skipped', reason: '未生成代码' });
        continue;
      }
      const current = await this.prisma.codeVersion.findUnique({
        where: { artifactId_versionNo: { artifactId: artifact.id, versionNo: artifact.currentVersion } },
      });
      if (!current) throw new Error(`代码产物 ${artifact.id} 的当前版本 ${artifact.currentVersion} 不存在`);
      const outcome = await runArtifactCode(artifact, current.content, baseUrl, matrix);
      const status = outcome.skipped ? 'skipped' : (outcome.passed ? 'passed' : 'failed');
      const reqRefs = await this.requirementRefs(tc.id);
      const result = await this.prisma.executionResult.create({
        data: {
          runId: run.id, testcaseId: tc.id, testcaseVersion: tc.currentVersion,
          codeVersion: artifact.currentVersion, requirementRefs: reqRefs,
          status, evidence: evidenceOf(outcome) as any,
        },
      });
      summary[status] += 1;
      const detail: Record<string, unknown> = {
        code: tc.code, status, engine: outcome.engine ?? 'pytest',
        flaky: flakyIds.has(tc.id),
      };
      const projects: Record<string, string> = {};
      for (const t of outcome.tests ?? []) {
        const name = t.project || '';
        if (!name) continue;
        if (t.status === 'failed') {
          projects[name] = 'failed';
        } else if (t.status === 'passed' && projects[name] !== 'failed') {
          projects[name] = 'passed';
        } else if (!(name in projects)) {
          projects[name] = 'skipped';
        }
      }
      if (Object.keys(projects).length) detail.projects = projects;
      if (status === 'failed' && flakyIds.has(tc.id)) {
        detail.flaky_note = 'flaky 隔离：不自动建 BUG';
      }
      if (status === 'failed' && !flakyIds.has(tc.id)) {
        const project = await this.prisma.project.findUnique({ where: { id: tc.projectId } });
        const { defect, created } = await this.defects.autoCreate({
          project: project as Project, testcase: tc, executionResult: result,
          title: `用例 ${tc.code}《${tc.title}》执行失败`,
          description: outcome.output.slice(0, 2000), user,
        });
        detail.defect = { id: defect.id, code: defect.code, created };
      }
      summary.details.push(detail);
    }
    await this.prisma.executionRun.update({ where: { id: run.id }, data: { status: 'finished' } });
    return summary;
  }

  /**
   * 执行所有到期的定时计划（移植 Django run_due_plans，
   * 原由管理命令 run_due_plans / start-scheduler.sh 每分钟调用）。
   * NestJS 侧暂无内置调度进程：由外部 scheduler 周期调用本方法即可
   * （后续可挂 Cron/ BullMQ 重复任务，调用点不变）。
   */
  async duePlans(now: Date = new Date()): Promise<Array<{ plan_id: number; run_id: number; total: number }>> {
    const due = await this.prisma.testPlan.findMany({
      where: { scheduleEnabled: true, nextRunAt: { lte: now } },
      orderBy: { id: 'asc' },
    });
    const ran: Array<{ plan_id: number; run_id: number; total: number }> = [];
    for (const plan of due) {
      const summary = await this.runPlan(plan, { baseUrl: plan.scheduleBaseUrl });
      const nextRunAt = computeNextRun(plan, now);
      await this.prisma.testPlan.update({
        where: { id: plan.id }, data: { lastRunAt: now, nextRunAt },
      });
      ran.push({
        plan_id: plan.id,
        run_id: summary.run_id as number,
        total: summary.total as number,
      });
    }
    return ran;
  }
}
