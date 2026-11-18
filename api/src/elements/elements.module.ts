import { Module } from '@nestjs/common';
import { AuthModule } from '../auth/auth.module';
import { TestcasesModule } from '../testcases/testcases.module';
import { CodegenModule } from '../codegen/codegen.module';
import { AssetsElementsController, ProjectElementsController } from './elements.controller';
import { ElementsService } from './elements.service';
import { CrawlService } from './crawl.service';

/**
 * 元素域：元素库（插件同步/列表/删除/生成用例/截图）+ 页面自动抓取
 * （TS 爬虫优先、Python 子进程回退）。待主代理在 app.module.ts 里挂载。
 */
@Module({
  imports: [AuthModule, TestcasesModule, CodegenModule],
  controllers: [AssetsElementsController, ProjectElementsController],
  providers: [ElementsService, CrawlService],
  exports: [ElementsService, CrawlService],
})
export class ElementsModule {}
