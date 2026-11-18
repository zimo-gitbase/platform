import { Module } from '@nestjs/common';
import { ExecutionsModule } from '../executions/executions.module';
import { AssistantController } from './assistant.controller';
import { AssistantService } from './assistant.service';

/**
 * AI 助手（迁移第三步·增量 5）：全局只读问答，证据包按项目拼装后经 magpie 回答。
 * Flaky 计算复用 executions 域 FlakyService；LLM 走全局 CommonModule 的 LlmService。
 */
@Module({
  imports: [ExecutionsModule],
  controllers: [AssistantController],
  providers: [AssistantService],
  exports: [AssistantService],
})
export class AssistantModule {}
