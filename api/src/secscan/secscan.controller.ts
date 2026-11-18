/**
 * 安全域控制器：与 Django apps/secscan/views.py 契约对等。
 * - POST security-runs 返回 201；GET 返回 {"runs": [...]}（近 50 条）；
 * - baseline：POST 返回 {"engine", "count"}，无完成运行 → ValueError 口径 500；
 *   GET 返回 {"baselines": {engine: {count, updated_at}}}；
 * - ai-analyze：仅 POST（其余方法按 Django ValueError 口径 500），成功返回
 *   serialize(run) + ai_message，失败 ValueError 口径 500；
 * - engine 校验文案与 Django 逐字一致。
 */
import { All, Body, Controller, Get, HttpCode, Param, Post, Req } from '@nestjs/common';
import { PrismaService } from '../prisma/prisma.service';
import { AuthService } from '../auth/auth.service';
import { notFound, parseId } from '../testcases/testcases.service';
import { valueError } from '../projects-ext/util';
import { SecscanService } from './secscan.service';
import { AiAnalysisService } from './ai-analysis';

const ENGINES = new Set(['zap', 'semgrep', 'osv', 'gitleaks', 'nuclei']);
const ENGINE_ERROR = 'engine 只能是 zap / semgrep / osv / gitleaks / nuclei';

@Controller()
export class SecscanController {
  constructor(
    private readonly secscan: SecscanService,
    private readonly aiAnalysis: AiAnalysisService,
    private readonly prisma: PrismaService,
    private readonly auth: AuthService,
  ) {}

  private async getProjectOr404(projectId: number) {
    const project = await this.prisma.project.findUnique({ where: { id: projectId } });
    if (!project) throw notFound();
    return project;
  }

  @Get('projects/:projectId/security-runs')
  async listRuns(@Param('projectId') projectId: string) {
    const id = parseId(projectId);
    await this.getProjectOr404(id);
    return { runs: await this.secscan.listRuns(id) };
  }

  @Post('projects/:projectId/security-runs')
  @HttpCode(201)
  async createRun(
    @Param('projectId') projectId: string,
    @Req() req: any, @Body() body: any,
  ) {
    const id = parseId(projectId);
    const project = await this.getProjectOr404(id);
    const data = body || {};
    const engine = data.engine ?? '';
    if (!ENGINES.has(engine)) throw valueError(ENGINE_ERROR);
    const target = String(data.target || '').trim();
    if (!target) throw valueError('需要 target（zap/nuclei 为 URL，源码扫描为服务器本地目录）');
    const operator = req.user ?? (await this.auth.operator());
    const run = await this.secscan.runSecurityScan(project, { engine, target, user: operator });
    return this.secscan.serialize(run);
  }

  @Get('projects/:projectId/security-baseline')
  async getBaseline(@Param('projectId') projectId: string) {
    const id = parseId(projectId);
    const project = await this.getProjectOr404(id);
    return { baselines: await this.secscan.baselinesSummary(project) };
  }

  @Post('projects/:projectId/security-baseline')
  @HttpCode(200)
  async setBaseline(
    @Param('projectId') projectId: string,
    @Req() req: any, @Body() body: any,
  ) {
    const id = parseId(projectId);
    const project = await this.getProjectOr404(id);
    const data = body || {};
    const engine = data.engine ?? '';
    if (!ENGINES.has(engine)) throw valueError(ENGINE_ERROR);
    const operator = req.user ?? (await this.auth.operator());
    const count = await this.secscan.setBaseline(project, engine, operator);
    if (count < 0) throw valueError('该引擎尚无完成的扫描运行，无法设置基线');
    return { engine, count };
  }

  @All('security-runs/:runId/ai-analyze')
  async aiAnalyze(
    @Param('runId') runId: string,
    @Req() req: any,
  ) {
    const id = parseId(runId);
    const run = await this.prisma.securityRun.findUnique({ where: { id } });
    if (!run) throw notFound();
    if (req.method !== 'POST') throw valueError('仅支持 POST');
    const result = await this.aiAnalysis.analyzeRun(run);
    if (!result.ok) throw valueError(result.message || 'AI 分析失败');
    const fresh = await this.prisma.securityRun.findUnique({ where: { id } });
    return { ...(await this.secscan.serialize(fresh)), ai_message: result.message };
  }
}
