import { Controller, Get, Param } from '@nestjs/common';
import { PrismaService } from '../prisma/prisma.service';
import { ApiError } from '../common/api-exception.filter';
import { TraceabilityService } from './traceability.service';

/** 追溯矩阵：与 Django apps/traceability/views.py traceability_matrix 对等。 */
@Controller('projects/:projectId/traceability')
export class TraceabilityController {
  constructor(
    private readonly prisma: PrismaService,
    private readonly traceability: TraceabilityService,
  ) {}

  @Get()
  async matrix(@Param('projectId') projectId: string) {
    const id = Number(projectId);
    const project = Number.isInteger(id)
      ? await this.prisma.project.findUnique({ where: { id } })
      : null;
    if (!project) throw new ApiError('资源不存在：请检查 ID 是否正确', 404);
    return this.traceability.buildMatrix(project);
  }
}
