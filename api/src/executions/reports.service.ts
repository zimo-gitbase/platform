import { Injectable } from '@nestjs/common';
import type { Project } from '@prisma/client';
import { PrismaService } from '../prisma/prisma.service';
import { TraceabilityService } from '../traceability/traceability.service';
import { FlakyService, pyRound } from './flaky';

/**
 * 测试报告聚合（移植 Django apps/executions/reports.py）：
 * 执行统计、通过率、缺陷分布、覆盖率、最近结果、近 14 天趋势、Flaky 区。
 */
@Injectable()
export class ReportsService {
  constructor(
    private readonly prisma: PrismaService,
    private readonly traceability: TraceabilityService,
    private readonly flaky: FlakyService,
  ) {}

  async buildProjectReport(project: Project): Promise<Record<string, unknown>> {
    const scope = { run: { plan: { projectId: project.id } } };
    const total = await this.prisma.executionResult.count({ where: scope });
    const passed = await this.prisma.executionResult.count({ where: { ...scope, status: 'passed' } });
    const failed = await this.prisma.executionResult.count({ where: { ...scope, status: 'failed' } });
    const defects = await this.prisma.defect.findMany({
      where: { projectId: project.id }, orderBy: { id: 'asc' },
    });
    const matrix = await this.traceability.buildMatrix(project);
    const recentRows = await this.prisma.executionResult.findMany({
      where: scope,
      include: { testcase: { select: { code: true, title: true } } },
      orderBy: [{ createdAt: 'desc' }, { id: 'desc' }],
      take: 20,
    });
    const recent = recentRows.map((r) => ({
      result_id: r.id,
      testcase_code: r.testcase.code,
      testcase_title: r.testcase.title,
      testcase_version: r.testcaseVersion,
      code_version: r.codeVersion,
      status: r.status,
      requirement_refs: r.requirementRefs,
      created_at: r.createdAt ? r.createdAt.toISOString() : null,
    }));
    const defectsByStatus: Record<string, number> = {};
    for (const d of defects) defectsByStatus[d.status] = (defectsByStatus[d.status] ?? 0) + 1;
    const [reqCount, caseCount] = await Promise.all([
      this.prisma.requirement.count({ where: { projectId: project.id } }),
      this.prisma.testCase.count({ where: { projectId: project.id } }),
    ]);
    return {
      project: { id: project.id, key: project.key, name: project.name },
      counts: {
        requirements: reqCount,
        testcases: caseCount,
        defects: defects.length,
        executions: total,
      },
      executions: {
        total, passed, failed,
        pass_rate: total ? passed / total : 0.0,
      },
      defects_by_status: defectsByStatus,
      coverage: matrix.coverage,
      orphan_defects: matrix.orphan_defects,
      recent_results: recent,
      trends: await this.buildTrends(project),
      flaky_cases: await this.flaky.computeFlaky(project.id),
    };
  }

  /** 近 N 天趋势：每天执行数/通过率/新建缺陷数（报告页画图用）。按 UTC 日界（与 Django TIME_ZONE=UTC 的 __date 口径一致）。 */
  async buildTrends(project: Project, days = 14): Promise<{ days: Array<Record<string, unknown>> }> {
    const now = new Date();
    const todayUtc = Date.UTC(now.getUTCFullYear(), now.getUTCMonth(), now.getUTCDate());
    const rows: Array<Record<string, unknown>> = [];
    for (let offset = days - 1; offset >= 0; offset--) {
      const dayStart = new Date(todayUtc - offset * 86400_000);
      const dayEnd = new Date(dayStart.getTime() + 86400_000);
      const scope = {
        run: { plan: { projectId: project.id } },
        createdAt: { gte: dayStart, lt: dayEnd },
      };
      const [total, passed, failed, defectsCreated] = await Promise.all([
        this.prisma.executionResult.count({ where: scope }),
        this.prisma.executionResult.count({ where: { ...scope, status: 'passed' } }),
        this.prisma.executionResult.count({ where: { ...scope, status: 'failed' } }),
        this.prisma.defect.count({
          where: { projectId: project.id, createdAt: { gte: dayStart, lt: dayEnd } },
        }),
      ]);
      rows.push({
        date: dayStart.toISOString().slice(0, 10),
        total, passed, failed,
        pass_rate: total ? pyRound(passed / total, 4) : null,
        defects_created: defectsCreated,
      });
    }
    return { days: rows };
  }
}
