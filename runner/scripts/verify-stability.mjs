#!/usr/bin/env node
/**
 * 稳定性压测脚本（不变量 5）：
 * 连续执行 10 遍完整浏览器不变量套件，统计通过率、单轮耗时、平均耗时，
 * 并在每一轮结束后核查系统无残留 platform-browser-session Chromium 进程与临时 profile 目录。
 */
import { execFileSync, spawnSync } from 'child_process';
import * as fs from 'fs';
import * as os from 'os';
import * as path from 'path';
import { fileURLToPath } from 'url';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const RUNS = Number(process.env.STABILITY_RUNS || 10);

function countResidualProcesses() {
  try {
    const out = execFileSync('ps', ['-axo', 'pid=,args='], { encoding: 'utf8', stdio: ['ignore', 'pipe', 'ignore'] });
    return out
      .split('\n')
      .filter((line) => line.includes('--platform-browser-session='))
      .length;
  } catch {
    return 0;
  }
}

function countResidualProfileDirs() {
  try {
    return fs.readdirSync(os.tmpdir()).filter((name) => name.startsWith('platform-chromium-')).length;
  } catch {
    return 0;
  }
}

const buildRes = spawnSync('npm', ['run', 'build'], { cwd: ROOT, stdio: 'inherit' });
if (buildRes.status !== 0) process.exit(buildRes.status || 1);

const records = [];
for (let i = 1; i <= RUNS; i++) {
  const t0 = Date.now();
  const res = spawnSync('npx', ['playwright', 'test', '--config=playwright.browser.config.ts'], {
    cwd: ROOT,
    stdio: 'pipe',
    encoding: 'utf8',
    env: { ...process.env, CI: 'true' },
  });
  const ms = Date.now() - t0;
  const residualProcs = countResidualProcesses();
  const residualDirs = countResidualProfileDirs();
  const passed = res.status === 0 && residualProcs === 0 && residualDirs === 0;
  records.push({ run: i, passed, ms, exitCode: res.status, residualProcs, residualDirs });
  console.log(
    `Run ${String(i).padStart(2, ' ')}/${RUNS}: ${passed ? 'PASS' : 'FAIL'} | ${(ms / 1000).toFixed(2)}s | residualProcs=${residualProcs} | residualDirs=${residualDirs}`,
  );
  if (!passed) {
    console.error(res.stdout);
    console.error(res.stderr);
  }
}

const passedCount = records.filter((r) => r.passed).length;
const times = records.map((r) => r.ms);
const avgMs = Math.round(times.reduce((a, b) => a + b, 0) / times.length);
const minMs = Math.min(...times);
const maxMs = Math.max(...times);

console.log('\n========== 10 连跑压测汇总 ==========');
console.log(`通过率: ${passedCount}/${RUNS} (${((passedCount / RUNS) * 100).toFixed(1)}%)`);
console.log(`耗时统计: avg=${(avgMs / 1000).toFixed(2)}s | min=${(minMs / 1000).toFixed(2)}s | max=${(maxMs / 1000).toFixed(2)}s`);
console.log(`进程残留: ${records.reduce((s, r) => s + r.residualProcs, 0)} | 临时目录残留: ${records.reduce((s, r) => s + r.residualDirs, 0)}`);

if (passedCount !== RUNS) {
  process.exit(1);
}
