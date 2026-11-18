import { Module } from '@nestjs/common';
import { AuthModule } from '../auth/auth.module';
import { ChaosController } from './chaos.controller';
import { ChaosService } from './chaos.service';

/**
 * 容错域（迁移第三步·增量 6）：Toxiproxy 故障演练四步环
 *（基线 → 建代理 → 加 toxic → 观测 → finally 必删代理），白名单边界与 Django 对等。
 */
@Module({
  imports: [AuthModule],
  controllers: [ChaosController],
  providers: [ChaosService],
  exports: [ChaosService],
})
export class ChaosModule {}
