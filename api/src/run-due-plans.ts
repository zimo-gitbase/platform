/**
 * 定时计划执行入口（供外部调度器周期调用，如每分钟跑一次）：
 *   node dist/run-due-plans.js
 * 找出所有已启用定时且到期的计划（nextRunAt <= now），逐个执行并回写
 * lastRunAt / nextRunAt。平台根目录另有 start-scheduler-api.sh 循环调用本入口。
 */
import { NestFactory } from '@nestjs/core';
import { AppModule } from './app.module';
import { PlansService } from './executions/plans.service';

async function main() {
  const app = await NestFactory.createApplicationContext(AppModule, { logger: ['error', 'warn'] });
  try {
    const plans = app.get(PlansService);
    const results = await plans.duePlans(new Date());
    console.log(JSON.stringify({ ran_at: new Date().toISOString(), due: results.length, results }));
  } finally {
    await app.close();
  }
}
main().catch((e) => {
  console.error('run-due-plans failed:', e);
  process.exit(1);
});
