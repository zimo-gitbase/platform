/**
 * 性能域控制器：与 Django apps/perf/views.py 契约对等。
 * - POST 返回 201 serialize(run)；GET 返回 {"runs": [...]}（近 50 条）；
 * - kind/target_url 校验走 Django ValueError 口径：500「服务器内部错误：…」；
 * - 项目不存在 404（统一文案）。
 */
import { Body, Controller, Get, HttpCode, Param, Post, Req } from '@nestjs/common';
import { PrismaService } from '../prisma/prisma.service';
import { AuthService } from '../auth/auth.service';
import { notFound, parseId } from '../testcases/testcases.service';
import { valueError } from '../projects-ext/util';
import { PerfService } from './perf.service';

@Controller('projects/:projectId')
export class PerfController {
  constructor(
    private readonly perf: PerfService,
    private readonly prisma: PrismaService,
    private readonly auth: AuthService,
  ) {}

  private async getProjectOr404(projectId: number) {
    const project = await this.prisma.project.findUnique({ where: { id: projectId } });
    if (!project) throw notFound();
    return project;
  }

  @Get('perf-runs')
  async list(@Param('projectId') projectId: string) {
    const id = parseId(projectId);
    await this.getProjectOr404(id);
    const runs = await this.perf.listRuns(id);
    return { runs };
  }

  @Post('perf-runs')
  @HttpCode(201)
  async create(
    @Param('projectId') projectId: string,
    @Req() req: any, @Body() body: any,
  ) {
    const id = parseId(projectId);
    const project = await this.getProjectOr404(id);
    const data = body || {};
    const kind = data.kind ?? 'k6';
    if (kind !== 'k6' && kind !== 'lighthouse') throw valueError('kind 只能是 k6 或 lighthouse');
    const targetUrl = String(data.target_url || '').trim();
    if (!targetUrl) throw valueError('需要 target_url');
    const config: Record<string, any> = {};
    for (const k of ['vus', 'duration_s', 'p95_ms', 'error_rate_max', 'method', 'min_score']) {
      if (k in data) config[k] = data[k];
    }
    const operator = req.user ?? (await this.auth.operator());
    const run = await this.perf.runPerfCheck(project, {
      kind, targetUrl, config, user: operator,
    });
    return this.perf.serialize(run);
  }
}
