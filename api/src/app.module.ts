import { Module } from '@nestjs/common';
import { APP_GUARD } from '@nestjs/core';
import { PrismaModule } from './prisma/prisma.module';
import { CommonModule } from './common/common.module';
import { AuthModule } from './auth/auth.module';
import { RequirementsModule } from './requirements/requirements.module';
import { TestcasesModule } from './testcases/testcases.module';
import { TraceabilityModule } from './traceability/traceability.module';
import { DefectsModule } from './defects/defects.module';
import { CodegenModule } from './codegen/codegen.module';
import { ExecutionsModule } from './executions/executions.module';
import { ElementsModule } from './elements/elements.module';
import { ProjectsExtModule } from './projects-ext/projects-ext.module';
import { AssistantModule } from './assistant/assistant.module';
import { PerfModule } from './perf/perf.module';
import { SecscanModule } from './secscan/secscan.module';
import { ChaosModule } from './chaos/chaos.module';
import { PipelineModule } from './pipeline/pipeline.module';
import { InsightsModule } from './insights/insights.module';
import { ParityModule } from './parity/parity.module';
import { AuthGuard } from './auth/auth.guard';
import { ProjectsModule } from './projects/projects.module';
import { HealthController } from './health.controller';

@Module({
  imports: [PrismaModule, CommonModule, AuthModule, ProjectsModule, RequirementsModule, TestcasesModule, TraceabilityModule, DefectsModule, CodegenModule, ExecutionsModule, ElementsModule, ProjectsExtModule, AssistantModule, PerfModule, SecscanModule, ChaosModule, PipelineModule, InsightsModule, ParityModule],
  controllers: [HealthController],
  providers: [{ provide: APP_GUARD, useClass: AuthGuard }],
})
export class AppModule {}
