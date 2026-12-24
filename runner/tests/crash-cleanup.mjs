#!/usr/bin/env node
/**
 * 进程生命周期不变量（不变量 1）反证测试：
 * 故意在真实 Chromium 启动并加载页面后，通过 3 种致命路径中断子进程：
 *   1. uncaughtException（测试用例中途崩溃）
 *   2. SIGINT（模拟 Ctrl+C 中断）
 *   3. SIGTERM（模拟 CI/容器强行终止）
 *
 * 每次中断后，从 OS 进程表（ps）与文件系统同时断言：
 *   - 对应 sessionId 的 Chromium 进程残留 === 0
 *   - 临时 profile/sessionDir 目录已被彻底删除
 */
import * as fs from 'fs';
import * as path from 'path';
import { spawn } from 'child_process';
import { fileURLToPath } from 'url';
import { createRequire } from 'module';

const require = createRequire(import.meta.url);
const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const { findChromiumPidsBySession } = require(path.join(ROOT, 'dist', 'browser', 'index.js'));

const WORKER_SCRIPT = `
const { browserManager } = require(${JSON.stringify(path.join(ROOT, 'dist', 'browser', 'index.js'))});
(async () => {
  const mode = process.env.CRASH_MODE;
  const sessionId = process.env.CRASH_SESSION_ID;
  const managed = await browserManager.launch({ sessionId, headless: true });
  const ctx = await managed.newContext();
  const page = await ctx.newPage();
  await page.setContent('<h1>crash-cleanup-target</h1>');
  // 通知父进程：浏览器已真实启动，准备接受崩溃注入
  console.log('READY:' + JSON.stringify({ sessionId: managed.sessionId, sessionDir: managed.sessionDir, pid: managed.pid }));
  if (mode === 'uncaught') {
    setTimeout(() => {
      throw new Error('INTENTIONAL_CRASH_FOR_INVARIANT_1');
    }, 50);
  } else {
    // 保持运行直到收到 SIGINT / SIGTERM
    setInterval(() => {}, 1000);
  }
})();
`;

async function waitUntilZero(fn, timeoutMs = 4000) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    if (fn()) return true;
    await new Promise((r) => setTimeout(r, 80));
  }
  return fn();
}

async function runCrashCase(mode) {
  const sessionId = `crash-${mode}-${process.pid}-${Date.now().toString(36)}`;
  const child = spawn(process.execPath, ['-e', WORKER_SCRIPT], {
    cwd: ROOT,
    env: { ...process.env, CRASH_MODE: mode, CRASH_SESSION_ID: sessionId },
    stdio: ['ignore', 'pipe', 'pipe'],
  });

  let readyInfo = null;
  let stderr = '';
  child.stderr.on('data', (c) => (stderr += c.toString('utf8')));

  await new Promise((resolve, reject) => {
    const timer = setTimeout(() => reject(new Error(`[${mode}] 子进程等待 READY 超时\nstderr=${stderr}`)), 15000);
    let buf = '';
    child.stdout.on('data', (chunk) => {
      buf += chunk.toString('utf8');
      for (const line of buf.split('\n')) {
        if (line.startsWith('READY:')) {
          readyInfo = JSON.parse(line.slice('READY:'.length));
          clearTimeout(timer);
          resolve();
        }
      }
    });
    child.once('exit', (code) => {
      if (!readyInfo) {
        clearTimeout(timer);
        reject(new Error(`[${mode}] 子进程在 READY 前退出 (code=${code})\nstderr=${stderr}`));
      }
    });
  });

  // 崩溃前先实证：OS 进程表里确实跑着真实的 Chromium 进程，且临时目录确实存在
  const beforePids = findChromiumPidsBySession(sessionId);
  if (beforePids.length === 0) {
    throw new Error(`[${mode}] 崩溃前未检测到 Chromium 进程，反证前提不成立！`);
  }
  if (!fs.existsSync(readyInfo.sessionDir)) {
    throw new Error(`[${mode}] 崩溃前临时目录不存在：${readyInfo.sessionDir}`);
  }

  // 触发信号中断（uncaught 模式由子进程自己抛异常崩溃）
  if (mode === 'SIGINT') child.kill('SIGINT');
  if (mode === 'SIGTERM') child.kill('SIGTERM');

  const exitCode = await new Promise((resolve) => {
    child.once('exit', (code, signal) => resolve(code ?? signal));
  });

  // 断言 OS 中残留 Chromium 进程 === 0 且临时目录被彻底删除
  const pidsCleared = await waitUntilZero(() => findChromiumPidsBySession(sessionId).length === 0, 4000);
  const afterPids = findChromiumPidsBySession(sessionId);
  const dirExists = fs.existsSync(readyInfo.sessionDir);

  if (!pidsCleared || afterPids.length > 0) {
    throw new Error(`[${mode}] 进程泄漏！残留 Chromium PIDs: ${JSON.stringify(afterPids)}`);
  }
  if (dirExists) {
    throw new Error(`[${mode}] 临时 profile 目录泄漏！仍存在: ${readyInfo.sessionDir}`);
  }

  console.log(
    `PASS [crash:${mode}] beforePids=${beforePids.length} -> exit=${exitCode} -> afterPids=0, profileDirCleaned=true`,
  );
}

async function main() {
  for (const mode of ['uncaught', 'SIGINT', 'SIGTERM']) {
    await runCrashCase(mode);
  }
  console.log('ALL CRASH CLEANUP INVARIANTS PASSED (0 residual Chromium processes, 0 residual profile dirs)');
}

main().catch((err) => {
  console.error('FAIL', err);
  process.exit(1);
});
