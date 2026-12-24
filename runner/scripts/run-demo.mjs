#!/usr/bin/env node
/**
 * 一键验收 Demo：
 * 一次命令跑通「构建 -> 6 大不变量套件 -> 故意崩溃进程回收反证 -> 真实失败注入产物验证 -> 真实平台站点 E2E」。
 */
import { spawnSync } from 'child_process';
import * as path from 'path';
import { fileURLToPath } from 'url';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');

function runStep(title, cmd, args) {
  console.log(`\n========== ${title} ==========`);
  const t0 = Date.now();
  const res = spawnSync(cmd, args, { cwd: ROOT, stdio: 'inherit', env: process.env });
  const elapsed = ((Date.now() - t0) / 1000).toFixed(2);
  if (res.status !== 0) {
    console.error(`\n[DEMO FAILED] ${title} 失败（耗时 ${elapsed}s，退出码 ${res.status}）`);
    process.exit(res.status || 1);
  }
  console.log(`[OK] ${title}（耗时 ${elapsed}s）`);
}

runStep('1/5 编译 TypeScript 浏览器核心层', 'npm', ['run', 'build']);
runStep('2/5 运行 6 大核心不变量与穿透定位套件', 'npm', ['run', 'test:browser']);
runStep('3/5 运行故意崩溃进程清理反证（uncaught/SIGINT/SIGTERM）', 'npm', ['run', 'test:crash']);
runStep('4/5 运行真实失败注入与 Trace/截图/视频产物校验', 'npm', ['run', 'test:failure-injection']);
runStep('5/5 运行真实平台前端站点 E2E（http://localhost:5173）', 'npm', ['run', 'test:platform']);

console.log('\n🎉 ALL DEMO CHECKS PASSED!');
