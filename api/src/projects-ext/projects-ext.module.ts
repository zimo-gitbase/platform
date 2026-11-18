import { Module } from '@nestjs/common';
import { AuthModule } from '../auth/auth.module';
import { TestcasesModule } from '../testcases/testcases.module';
import { CodegenModule } from '../codegen/codegen.module';
import { ProjectsExtController, EnvRecipeActionController } from './projects-ext.controller';
import { ProjectsExtService } from './projects-ext.service';
import { ContractService } from './contract';
import { EnvRecipesService } from './envrecipes';
import { FuzzService } from './fuzz';

/**
 * 项目扩展域（迁移第三步·增量 5）：接口发现 / 契约快照 / 接口 Fuzz /
 * 环境配方 / 基础安全扫描 / 环境自检与自动补齐。
 * provision 实现复用 executions 域的纯函数（provision/provisionStatus，非 DI）。
 */
@Module({
  imports: [AuthModule, TestcasesModule, CodegenModule],
  controllers: [ProjectsExtController, EnvRecipeActionController],
  providers: [ProjectsExtService, ContractService, EnvRecipesService, FuzzService],
  exports: [ProjectsExtService, ContractService, EnvRecipesService, FuzzService],
})
export class ProjectsExtModule {}
