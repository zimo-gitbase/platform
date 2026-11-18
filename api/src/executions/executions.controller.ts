import {
  Body, Controller, Get, HttpCode, Param, Post, Req, Res,
} from '@nestjs/common';
import { Response } from 'express';
import type { User } from '@prisma/client';
import { PrismaService } from '../prisma/prisma.service';
import { AuthService } from '../auth/auth.service';
import { ApiError } from '../common/api-exception.filter';
import { ExecutionsService, NOT_FOUND } from './executions.service';
import { PlansService, computeNextRun, planScheduleDict } from './plans.service';
import { ReportsService } from './reports.service';

const MATRIX_BROWSERS = new Set(['chromium', 'firefox', 'webkit']);
const MATRIX_DEVICES = new Set(['iPhone 14', 'iPhone 15', 'Pixel 7', 'Pixel 8', 'iPad Pro 11']);

function parseId(raw: string): number {
  const n = Number(raw);
  return Number.isInteger(n) ? n : NaN;
}

@Controller('testcases')
export class TestcaseRunController {
  constructor(
    private readonly executions: ExecutionsService,
    private readonly auth: AuthService,
  ) {}

  /** POST /api/testcases/:caseId/run ——执行单个用例的当前代码产物（Django ok() 为 200）。 */
  @Post(':caseId/run')
  @HttpCode(200)
  async run(@Param('caseId') caseId: string, @Body() body: any, @Req() req: any) {
    const operator: User = req.user ?? (await this.auth.operator());
    return this.executions.runTestcase(parseId(caseId), body || {}, operator);
  }
}

@Controller('executions')
export class ExecutionResultsController {
  constructor(private readonly executions: ExecutionsService) {}

  /** GET /api/executions/results/:resultId/trace ——下载 TS 执行的 trace.zip。 */
  @Get('results/:resultId/trace')
  async trace(@Param('resultId') resultId: string, @Res() res: Response) {
    const { blob, filename } = await this.executions.getTrace(parseId(resultId));
    res.setHeader('Content-Type', 'application/zip');
    res.setHeader('Content-Disposition', `attachment; filename="${filename}"`);
    return res.send(blob);
  }
}

@Controller('projects')
export class ProjectExecutionsController {
  constructor(
    private readonly prisma: PrismaService,
    private readonly reports: ReportsService,
    private readonly plans: PlansService,
  ) {}

  private async findProjectOr404(projectId: number) {
    const project = Number.isInteger(projectId)
      ? await this.prisma.project.findUnique({ where: { id: projectId } })
      : null;
    if (!project) throw new ApiError(NOT_FOUND, 404);
    return project;
  }

  /** GET /api/projects/:projectId/report/ ——项目报告（执行分布/趋势/Flaky/覆盖）。 */
  @Get(':projectId/report')
  async report(@Param('projectId') projectId: string) {
    const project = await this.findProjectOr404(parseId(projectId));
    return this.reports.buildProjectReport(project);
  }

  /** GET /api/projects/:projectId/plans/ ——计划列表（含调度字段）。 */
  @Get(':projectId/plans')
  async listPlans(@Param('projectId') projectId: string) {
    const project = await this.findProjectOr404(parseId(projectId));
    const rows = await this.prisma.testPlan.findMany({
      where: { projectId: project.id }, orderBy: { id: 'desc' },
    });
    return {
      plans: rows.map((pl) => ({
        id: pl.id, name: pl.name, snapshot: pl.snapshot, ...planScheduleDict(pl),
      })),
    };
  }

  /** POST /api/projects/:projectId/plans/ ——创建计划并冻结版本快照（201）。 */
  @Post(':projectId/plans')
  async createPlan(@Param('projectId') projectId: string, @Body() body: any, @Res() res: Response) {
    const project = await this.findProjectOr404(parseId(projectId));
    const data = body || {};
    if (!data.name || !data.testcase_ids) throw new ApiError('name 与 testcase_ids 必填');
    const plan = await this.plans.createPlan(
      project, String(data.name), (data.testcase_ids as unknown[]).map((i) => Number(i)),
    );
    return res.status(201).json({ plan_id: plan.id, snapshot: plan.snapshot });
  }
}

@Controller('plans')
export class PlansController {
  constructor(
    private readonly prisma: PrismaService,
    private readonly plans: PlansService,
    private readonly auth: AuthService,
  ) {}

  private async findPlanOr404(planId: number) {
    const plan = Number.isInteger(planId)
      ? await this.prisma.testPlan.findUnique({ where: { id: planId } })
      : null;
    if (!plan) throw new ApiError(NOT_FOUND, 404);
    return plan;
  }

  /** POST /api/plans/:planId/run ——执行计划（兼容矩阵过滤后透传 runner）。 */
  @Post(':planId/run')
  @HttpCode(200)
  async run(@Param('planId') planId: string, @Body() body: any, @Req() req: any) {
    const plan = await this.findPlanOr404(parseId(planId));
    const data = body || {};
    const browsers = ((data.browsers ?? []) as unknown[]).map(String).filter((b) => MATRIX_BROWSERS.has(b));
    const devices = ((data.devices ?? []) as unknown[]).map(String).filter((d) => MATRIX_DEVICES.has(d));
    const matrix = browsers.length || devices.length ? { browsers, devices } : null;
    const operator: User = req.user ?? (await this.auth.operator());
    return this.plans.runPlan(plan, { baseUrl: data.base_url ?? '', user: operator, matrix });
  }

  /** POST /api/plans/:planId/schedule ——设置定时回归（落库 + 计算 next_run_at）。 */
  @Post(':planId/schedule')
  @HttpCode(200)
  async schedule(@Param('planId') planId: string, @Body() body: any) {
    const plan = await this.findPlanOr404(parseId(planId));
    const data = body || {};
    const updated = {
      scheduleEnabled: !!data.enabled,
      scheduleType: data.type || plan.scheduleType,
      scheduleTime: data.time || plan.scheduleTime,
      intervalHours: Number(data.interval_hours || plan.intervalHours),
      scheduleBaseUrl: data.base_url !== undefined ? String(data.base_url) : plan.scheduleBaseUrl,
    };
    const saved = await this.prisma.testPlan.update({
      where: { id: plan.id },
      data: {
        ...updated,
        nextRunAt: updated.scheduleEnabled
          ? computeNextRun({ scheduleType: updated.scheduleType, scheduleTime: updated.scheduleTime, intervalHours: updated.intervalHours })
          : null,
      },
    });
    return { plan_id: saved.id, ...planScheduleDict(saved) };
  }
}
