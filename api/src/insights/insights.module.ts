import { Module } from '@nestjs/common';
import { EnvironmentCheckService } from './environment-check';
import { InsightsController } from './insights.controller';
import { InsightsService } from './insights.service';

/**
 * 洞察域（迁移第三步·增量 6）：效果基准 / ISO 29119 测试计划 / ISO 29119 过程审计，
 * 以及增量 7 的环境自检（/environment-check）。
 * PrismaModule 是 @Global，无需重复 import。
 * 能力自评仍在 ParityModule（依赖 ProjectKnowledge，未进 Prisma schema，见文档）。
 */
@Module({
  controllers: [InsightsController],
  providers: [InsightsService, EnvironmentCheckService],
  exports: [InsightsService, EnvironmentCheckService],
})
export class InsightsModule {}
