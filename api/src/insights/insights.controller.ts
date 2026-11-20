/**
 * 洞察域控制器：Django 三个只读审计接口的原生实现（GET，无鉴权覆盖差异）。
 * 契约（JSON 顶层字段）见 apps/projects/{benchmark,standards}.py，逐键对齐。
 */
import { Controller, Get, Param } from '@nestjs/common';
import { parseId } from '../testcases/testcases.service';
import { InsightsService } from './insights.service';

@Controller('projects/:projectId')
export class InsightsController {
  constructor(private readonly service: InsightsService) {}

  /** 效果基准：历史缺陷的可检测性（代理口径）。 */
  @Get('effectiveness')
  async effectiveness(@Param('projectId') projectId: string) {
    return this.service.effectiveness(parseId(projectId));
  }

  /** ISO/IEC/IEEE 29119-3 测试计划（含 markdown）。 */
  @Get('test-plan')
  async testPlan(@Param('projectId') projectId: string) {
    return this.service.testPlan(parseId(projectId));
  }

  /** ISO/IEC/IEEE 29119 过程审计。 */
  @Get('process-audit')
  async processAudit(@Param('projectId') projectId: string) {
    return this.service.processAudit(parseId(projectId));
  }
}
