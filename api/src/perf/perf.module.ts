import { Module } from '@nestjs/common';
import { AuthModule } from '../auth/auth.module';
import { PerfController } from './perf.controller';
import { PerfService } from './perf.service';

/**
 * 性能域（迁移第三步·增量 6）：k6 协议级压测 + Lighthouse 前端预算。
 * 判定靠阈值、白名单与 VU/时长硬上限与 Django 版逐项对等；未达标自动建性能缺陷。
 */
@Module({
  imports: [AuthModule],
  controllers: [PerfController],
  providers: [PerfService],
  exports: [PerfService],
})
export class PerfModule {}
