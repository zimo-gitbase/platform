import { Module } from '@nestjs/common';
import { AuthModule } from '../auth/auth.module';
import { TestcasesService } from './testcases.service';
import { ProjectTestcasesController, TestcaseDetailController } from './testcases.controller';
import { ProjectTestdataController, TestdataBatchController } from './testdata.controller';

@Module({
  imports: [AuthModule],
  controllers: [
    ProjectTestcasesController,
    TestcaseDetailController,
    ProjectTestdataController,
    TestdataBatchController,
  ],
  providers: [TestcasesService],
  exports: [TestcasesService],
})
export class TestcasesModule {}
