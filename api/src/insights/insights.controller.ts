/**
 * 洞察域控制器：Django 三个只读审计接口 + 环境自检 + 能力自评的原生实现（GET，无鉴权覆盖差异）。
 * 契约（JSON 顶层字段）见 apps/projects/{benchmark,standards}.py 与 apps/executions/envcheck.py，逐键对齐。
 */
import { Controller, Get, Param, Query } from '@nestjs/common';
import { parseId } from '../testcases/testcases.service';
import { EnvironmentCheckService } from './environment-check';
import { InsightsService } from './insights.service';

@Controller('projects/:projectId')
export class InsightsController {
  constructor(
    private readonly service: InsightsService,
    private readonly environment: EnvironmentCheckService,
  ) {}

  /**
   * 能力自评：知识资产 / 执行能力 / 适配矩阵 / 质量闭环 / 执行环境。
   * 完整路径：GET /api/projects/:projectId/capability-audit（Django `audit.py::audit` 同键）。
   */
  @Get('capability-audit')
  async capabilityAudit(@Param('projectId') projectId: string) {
    return this.service.capabilityAudit(parseId(projectId));
  }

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

  /**
   * 环境自检（`?os=` 覆盖被指导系统、`?appium_url=` 覆盖 Appium 地址）。
   * 完整路径：GET /api/projects/:projectId/environment-check（前缀来自 @Controller）。
   */
  @Get('environment-check')
  async environmentCheck(
    @Param('projectId') projectId: string,
    @Query('os') osOverride?: string,
    @Query('appium_url') appiumUrl?: string,
  ) {
    return this.environment.check(parseId(projectId), { os: osOverride, appium_url: appiumUrl });
  }
}
