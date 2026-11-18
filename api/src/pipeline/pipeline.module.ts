import { Module } from '@nestjs/common';
import { AuthModule } from '../auth/auth.module';
import { RequirementsModule } from '../requirements/requirements.module';
import { CodegenModule } from '../codegen/codegen.module';
import { ExecutionsModule } from '../executions/executions.module';
import { ProjectsExtModule } from '../projects-ext/projects-ext.module';
import { SecscanModule } from '../secscan/secscan.module';
import { PerfModule } from '../perf/perf.module';
import { ChaosModule } from '../chaos/chaos.module';
import { AssistantModule } from '../assistant/assistant.module';
import {
  PipelineRunController, ProjectPipelineController, SupervisorController,
} from './pipeline.controller';
import { PipelineService } from './pipeline.service';

/**
 * 一键全流程 + AI 测试主管（移植 Django apps/pipeline）：
 * 编排层只组装既有域服务（环境自检/用例生成/代码生成/计划执行/Fuzz/
 * 安全/性能/故障 + assistant 证据包 + 全局 LlmService），不重写引擎逻辑。
 */
@Module({
  imports: [
    AuthModule, RequirementsModule, CodegenModule, ExecutionsModule,
    ProjectsExtModule, SecscanModule, PerfModule, ChaosModule, AssistantModule,
  ],
  controllers: [ProjectPipelineController, PipelineRunController, SupervisorController],
  providers: [PipelineService],
  exports: [PipelineService],
})
export class PipelineModule {}
