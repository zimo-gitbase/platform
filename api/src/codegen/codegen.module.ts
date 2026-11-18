import { Module } from '@nestjs/common';
import { AuthModule } from '../auth/auth.module';
import { CodeController, TestcaseCodeController } from './codegen.controller';
import { CodegenService } from './codegen.service';

@Module({
  imports: [AuthModule],
  controllers: [TestcaseCodeController, CodeController],
  providers: [CodegenService],
  exports: [CodegenService],
})
export class CodegenModule {}
