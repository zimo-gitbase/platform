/**
 * 容错域控制器：与 Django apps/chaos/views.py 契约对等。
 * - POST 返回 201 serialize(run)；GET 返回 {"runs": [...]}（近 50 条）；
 * - toxic_type/target_url 校验走 Django ValueError 口径：500「服务器内部错误：…」；
 * - expectation 缺省 {"mode": "completes"}，name 缺省由 service 落「故障演练」。
 */
import { Body, Controller, Get, HttpCode, Param, Post, Req } from '@nestjs/common';
import { PrismaService } from '../prisma/prisma.service';
import { AuthService } from '../auth/auth.service';
import { notFound, parseId } from '../testcases/testcases.service';
import { valueError } from '../projects-ext/util';
import { ChaosService } from './chaos.service';

const TOXICS = new Set(['latency', 'bandwidth', 'timeout', 'slicer']);

@Controller('projects/:projectId')
export class ChaosController {
  constructor(
    private readonly chaos: ChaosService,
    private readonly prisma: PrismaService,
    private readonly auth: AuthService,
  ) {}

  private async getProjectOr404(projectId: number) {
    const project = await this.prisma.project.findUnique({ where: { id: projectId } });
    if (!project) throw notFound();
    return project;
  }

  @Get('chaos-runs')
  async list(@Param('projectId') projectId: string) {
    const id = parseId(projectId);
    await this.getProjectOr404(id);
    return { runs: await this.chaos.listRuns(id) };
  }

  @Post('chaos-runs')
  @HttpCode(201)
  async create(
    @Param('projectId') projectId: string,
    @Req() req: any, @Body() body: any,
  ) {
    const id = parseId(projectId);
    const project = await this.getProjectOr404(id);
    const data = body || {};
    const toxicType = data.toxic_type ?? 'latency';
    if (!TOXICS.has(toxicType)) {
      throw valueError('toxic_type 只能是 latency / bandwidth / timeout / slicer');
    }
    const targetUrl = String(data.target_url || '').trim();
    if (!targetUrl) throw valueError('需要 target_url');
    const operator = req.user ?? (await this.auth.operator());
    const run = await this.chaos.runChaos(project, {
      name: data.name ?? '', targetUrl, toxicType,
      params: data.params || {},
      expectation: data.expectation || { mode: 'completes' },
      user: operator,
    });
    return this.chaos.serialize(run);
  }
}
