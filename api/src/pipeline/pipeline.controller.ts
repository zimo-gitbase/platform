/**
 * 一键全流程 + AI 测试主管控制器：与 Django apps/pipeline/views.py 契约对等。
 * - POST projects/:projectId/pipeline-runs → 201 serialize(run)；GET 同路径 → {"runs": [...]}（近 50 条）；
 * - GET pipeline-runs/:id → serialize(run)；GET pipeline-runs/:id/report?format=md|html
 *   用 @Res() 直出 text/markdown（默认）或 text/html；
 * - POST projects/:projectId/supervisor/brief → 201 serialize_brief；GET .../supervisor/briefs → {"briefs": [...]}（近 20 条）；
 * - 项目/运行不存在 404（统一文案）；响应裸 JSON、错误 {"error": ...} 随全项目惯例。
 */
import {
  Body, Controller, Get, HttpCode, Param, Post, Query, Req, Res,
} from '@nestjs/common';
import { Response } from 'express';
import { PrismaService } from '../prisma/prisma.service';
import { AuthService } from '../auth/auth.service';
import { notFound, parseId } from '../testcases/testcases.service';
import { PipelineService, serializeBrief, serializeRun } from './pipeline.service';
import { buildReportHtml, buildReportMd } from './pipeline-report';

@Controller('projects/:projectId')
export class ProjectPipelineController {
  constructor(
    private readonly pipeline: PipelineService,
    private readonly prisma: PrismaService,
    private readonly auth: AuthService,
  ) {}

  private async getProjectOr404(projectId: number) {
    const project = await this.prisma.project.findUnique({ where: { id: projectId } });
    if (!project) throw notFound();
    return project;
  }

  @Post('pipeline-runs')
  @HttpCode(201)
  async create(
    @Param('projectId') projectId: string,
    @Req() req: any, @Body() body: any,
  ) {
    const project = await this.getProjectOr404(parseId(projectId));
    const data = body || {};
    const operator = req.user ?? (await this.auth.operator());
    const run = await this.pipeline.startPipeline(
      project, data.config || {}, operator, data.name ?? '');
    return serializeRun(run);
  }

  @Get('pipeline-runs')
  async list(@Param('projectId') projectId: string) {
    const project = await this.getProjectOr404(parseId(projectId));
    const runs = await this.prisma.pipelineRun.findMany({
      where: { projectId: project.id },
      orderBy: [{ createdAt: 'desc' }, { id: 'desc' }],
      take: 50,
      include: { createdBy: { select: { username: true } } },
    });
    return { runs: runs.map(serializeRun) };
  }
}

@Controller('pipeline-runs')
export class PipelineRunController {
  constructor(private readonly prisma: PrismaService) {}

  @Get(':id')
  async detail(@Param('id') id: string) {
    const run = await this.prisma.pipelineRun.findUnique({
      where: { id: parseId(id) },
      include: { createdBy: { select: { username: true } } },
    });
    if (!run) throw notFound();
    return serializeRun(run);
  }

  @Get(':id/report')
  async report(
    @Param('id') id: string, @Query('format') format: string, @Res() res: Response,
  ) {
    const run = await this.prisma.pipelineRun.findUnique({
      where: { id: parseId(id) },
      include: { project: true },
    });
    if (!run) throw notFound();
    if (format === 'html') {
      res.setHeader('Content-Type', 'text/html; charset=utf-8');
      res.send(await buildReportHtml(this.prisma, run));
    } else {
      res.setHeader('Content-Type', 'text/markdown; charset=utf-8');
      res.send(await buildReportMd(this.prisma, run));
    }
  }
}

@Controller('projects/:projectId/supervisor')
export class SupervisorController {
  constructor(
    private readonly pipeline: PipelineService,
    private readonly prisma: PrismaService,
    private readonly auth: AuthService,
  ) {}

  private async getProjectOr404(projectId: number) {
    const project = await this.prisma.project.findUnique({ where: { id: projectId } });
    if (!project) throw notFound();
    return project;
  }

  @Post('brief')
  @HttpCode(201)
  async createBrief(
    @Param('projectId') projectId: string,
    @Req() req: any, @Body() body: any,
  ) {
    const project = await this.getProjectOr404(parseId(projectId));
    const data = body || {};
    let run: any = null;
    if (data.pipeline_run_id) {
      run = await this.prisma.pipelineRun.findFirst({
        where: { id: Number(data.pipeline_run_id), projectId: project.id },
        include: { createdBy: { select: { username: true } } },
      });
      if (!run) throw notFound();
    }
    const operator = req.user ?? (await this.auth.operator());
    const brief = await this.pipeline.generateBrief(project, run, operator);
    return serializeBrief(brief);
  }

  @Get('briefs')
  async listBriefs(@Param('projectId') projectId: string) {
    const project = await this.getProjectOr404(parseId(projectId));
    const briefs = await this.prisma.supervisorBrief.findMany({
      where: { projectId: project.id },
      orderBy: [{ createdAt: 'desc' }, { id: 'desc' }],
      take: 20,
      include: { createdBy: { select: { username: true } } },
    });
    return { briefs: briefs.map(serializeBrief) };
  }
}
