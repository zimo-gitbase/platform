import { Body, Controller, Get, Param, Post, Req, Res } from '@nestjs/common';
import { Response } from 'express';
import { PrismaService } from '../prisma/prisma.service';
import { AuthService } from '../auth/auth.service';
import { ApiError } from '../common/api-exception.filter';
import { TestcasesService, notFound, parseId } from './testcases.service';
import { makeRecords, newRunId } from './datafactory';

/** Python int() 的近似：整数串/数字可转，非整数串按 Python 文案报错（Django 里该 ValueError 被视图捕获转 fail）。 */
function pythonInt(raw: unknown): number {
  if (typeof raw === 'number' && Number.isFinite(raw)) return Math.trunc(raw);
  if (typeof raw === 'boolean') return raw ? 1 : 0;
  if (typeof raw === 'string' && /^\s*[+-]?\d+\s*$/.test(raw)) return parseInt(raw, 10);
  throw new ApiError(`invalid literal for int() with base 10: '${String(raw)}'`);
}

/** 测试数据工厂：与 Django generate_testdata_view / cleanup_testdata_view / testdata_batch_detail 对等。 */
@Controller('projects/:projectId/testdata')
export class ProjectTestdataController {
  constructor(
    private readonly prisma: PrismaService,
    private readonly service: TestcasesService,
    private readonly auth: AuthService,
  ) {}

  @Get()
  async list(@Param('projectId') projectId: string) {
    const project = await this.service.getProjectOr404(parseId(projectId));
    const rows = await this.prisma.testDataBatch.findMany({
      where: { projectId: project.id }, orderBy: { id: 'desc' },
    });
    return {
      batches: rows.map((b) => ({
        id: b.id, kind: b.kind, run_id: b.runId, count: b.count,
        created_at: b.createdAt.toISOString(),
      })),
    };
  }

  @Post()
  async generate(
    @Param('projectId') projectId: string,
    @Req() req: any,
    @Body() body: any,
    @Res() res: Response,
  ) {
    const project = await this.service.getProjectOr404(parseId(projectId));
    const data = body || {};
    const kind = data.kind !== undefined ? data.kind : 'user';
    let records: Array<Record<string, unknown>>;
    try {
      const count = Math.min(pythonInt(data.count !== undefined ? data.count : 10), 500);
      records = makeRecords(String(kind), count);
    } catch (exc) {
      if (exc instanceof ApiError) throw exc;
      throw new ApiError(exc instanceof Error ? exc.message : String(exc));
    }
    const operator = req.user ?? (await this.auth.operator());
    const batch = await this.prisma.testDataBatch.create({
      data: {
        projectId: project.id, kind: String(kind),
        runId: data.run_id ? String(data.run_id) : newRunId(),
        count: records.length, records: records as any, createdById: operator.id,
      },
    });
    return res.status(201).json({
      id: batch.id, run_id: batch.runId, count: batch.count, records,
    });
  }

  @Post('cleanup')
  async cleanup(@Param('projectId') projectId: string, @Body() body: any) {
    const project = await this.service.getProjectOr404(parseId(projectId));
    const data = body || {};
    let where: Record<string, unknown>;
    if (data.run_id) {
      where = { projectId: project.id, runId: String(data.run_id) };
    } else if (data.batch_id) {
      where = { projectId: project.id, id: Number(data.batch_id) };
    } else {
      throw new ApiError('run_id 或 batch_id 必填');
    }
    const result = await this.prisma.testDataBatch.deleteMany({ where: where as any });
    return { deleted_batches: result.count };
  }
}

/** 批次详情：与 Django testdata_batch_detail 对等。 */
@Controller('testdata')
export class TestdataBatchController {
  constructor(private readonly prisma: PrismaService) {}

  @Get(':batchId')
  async detail(@Param('batchId') batchId: string) {
    const batch = await this.prisma.testDataBatch.findUnique({ where: { id: parseId(batchId) } });
    if (!batch) throw notFound();
    return {
      id: batch.id, kind: batch.kind, run_id: batch.runId,
      count: batch.count, records: batch.records,
    };
  }
}
