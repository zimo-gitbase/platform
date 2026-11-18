import { Module } from '@nestjs/common';
import { AuthModule } from '../auth/auth.module';
import { SecscanController } from './secscan.controller';
import { SecscanService } from './secscan.service';
import { AiAnalysisService } from './ai-analysis';

/**
 * 安全域（迁移第三步·增量 6）：ZAP / Semgrep / OSV / Gitleaks / Nuclei 五引擎，
 * 指纹归一 + 历史∪基线比对、只有新增高危自动建缺陷；含基线冻结与 AI 分诊分析。
 */
@Module({
  imports: [AuthModule],
  controllers: [SecscanController],
  providers: [SecscanService, AiAnalysisService],
  exports: [SecscanService, AiAnalysisService],
})
export class SecscanModule {}
