import { Module } from '@nestjs/common';
import { AuthModule } from '../auth/auth.module';
import { DefectsModule } from '../defects/defects.module';
import { TraceabilityModule } from '../traceability/traceability.module';
import {
  ExecutionResultsController, PlansController,
  ProjectExecutionsController, TestcaseRunController,
} from './executions.controller';
import { ExecutionsService } from './executions.service';
import { PlansService } from './plans.service';
import { ReportsService } from './reports.service';
import { FlakyService } from './flaky';

/**
 * 执行域（迁移第三步·增量 3）：单用例执行 / 计划编排与定时 / 报告 / trace 下载。
 * PlansService 对外导出：duePlans() 供后续调度接入（外部 scheduler 周期调用，
 * 对应 Django 的 run_due_plans 管理命令）。
 */
@Module({
  imports: [AuthModule, DefectsModule, TraceabilityModule],
  controllers: [
    TestcaseRunController, ExecutionResultsController,
    ProjectExecutionsController, PlansController,
  ],
  providers: [ExecutionsService, PlansService, ReportsService, FlakyService],
  exports: [ExecutionsService, PlansService, FlakyService],
})
export class ExecutionsModule {}
