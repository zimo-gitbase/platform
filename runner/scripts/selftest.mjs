#!/usr/bin/env node
/**
 * 自检脚本：构建 → 在 8939 端口启动服务 → 提交样例任务 → 轮询到终态 →
 * 断言 status=passed、用例非空 → 下载 trace 并断言是 non-empty zip。
 * 任一断言失败打印 FAIL 并以非零码退出。
 */
import { spawn, spawnSync } from 'child_process';
import * as fs from 'fs';
import * as os from 'os';
import * as path from 'path';
import { fileURLToPath } from 'url';
import { createRequire } from 'module';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const PORT = 8939;
const BASE = `http://127.0.0.1:${PORT}`;
let failures = 0;

function pass(msg) {
  console.log(`PASS ${msg}`);
}
function fail(msg) {
  failures += 1;
  console.log(`FAIL ${msg}`);
}
function check(cond, msg) {
  if (cond) pass(msg);
  else fail(msg);
}
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

/** 若 Playwright 自带 Chromium 未就位，找 ~/.cache/ms-playwright 里的缓存二进制做兜底。 */
function detectChromiumFallback() {
  if (process.env.PW_CHROMIUM_PATH) return process.env.PW_CHROMIUM_PATH;
  try {
    const require = createRequire(import.meta.url);
    const { chromium } = require('playwright-core');
    const expected = chromium.executablePath();
    if (expected && fs.existsSync(expected)) return '';
  } catch {
    /* 忽略，走缓存扫描 */
  }
  const cacheRoot = path.join(os.homedir(), '.cache', 'ms-playwright');
  try {
    const dirs = fs
      .readdirSync(cacheRoot)
      .filter((d) => d.startsWith('chromium-') && !d.includes('headless'))
      .sort()
      .reverse();
    for (const d of dirs) {
      for (const rel of ['chrome-linux64/chrome', 'chrome-linux/chrome', 'chrome-mac/Chromium.app/Contents/MacOS/Chromium']) {
        const p = path.join(cacheRoot, d, rel);
        if (fs.existsSync(p)) return p;
      }
    }
  } catch {
    /* 无缓存 */
  }
  return '';
}

async function main() {
  // 1) 构建
  const build = spawnSync('npm', ['run', 'build'], { cwd: ROOT, stdio: 'inherit' });
  check(build.status === 0, 'npm run build');

  // 2) 启动服务
  const fallback = detectChromiumFallback();
  if (fallback) {
    console.log(`INFO PW_CHROMIUM_PATH fallback: ${fallback}`);
  }
  const server = spawn(process.execPath, [path.join(ROOT, 'dist', 'server.js')], {
    cwd: ROOT,
    env: { ...process.env, PORT: String(PORT), ...(fallback ? { PW_CHROMIUM_PATH: fallback } : {}) },
    stdio: ['ignore', 'pipe', 'pipe'],
  });
  server.stdout.on('data', (c) => process.stdout.write(`[server] ${c}`));
  server.stderr.on('data', (c) => process.stdout.write(`[server] ${c}`));

  try {
    // 3) 等待 /health
    let health = null;
    for (let i = 0; i < 50 && !health; i++) {
      try {
        const r = await fetch(`${BASE}/health`);
        if (r.ok) health = await r.json();
      } catch {
        /* 服务还没起来 */
      }
      if (!health) await sleep(200);
    }
    check(!!health, 'GET /health responds');
    if (health) {
      check(health.ok === true && health.service === 'platform-runner', 'health payload shape');
      console.log(`INFO playwright version: ${health.playwright}`);
    }

    // 4) 提交样例任务
    const spec = fs.readFileSync(path.join(ROOT, 'fixtures', 'sample.spec.ts'), 'utf8');
    const fixtureUrl = 'file://' + path.join(ROOT, 'fixtures', 'page.html');
    const submit = await fetch(`${BASE}/jobs`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        files: [{ path: 'sample.spec.ts', content: spec }],
        timeout_seconds: 120,
        env: { FIXTURE_URL: fixtureUrl },
      }),
    });
    check(submit.status === 202, `POST /jobs -> 202 (got ${submit.status})`);
    const { job_id } = await submit.json();
    check(!!job_id, 'job_id returned');

    // 5) 轮询到终态
    let job = null;
    for (let i = 0; i < 90; i++) {
      const r = await fetch(`${BASE}/jobs/${job_id}`);
      job = await r.json();
      if (job && !['queued', 'running'].includes(job.status)) break;
      await sleep(1000);
    }
    check(!!job && !['queued', 'running'].includes(job.status), `job reached terminal state (${job && job.status})`);
    if (job) {
      console.log(`INFO job status=${job.status} exit_code=${job.exit_code}`);
      console.log('INFO output tail:\n' + String(job.output || '').slice(-1200));
      check(job.status === 'passed', 'job status == passed');
      check(Array.isArray(job.tests) && job.tests.length > 0, `tests array non-empty (${job.tests && job.tests.length})`);
      if (Array.isArray(job.tests) && job.tests.length) {
        check(job.tests.every((t) => t.status === 'passed'), 'all parsed tests passed');
      }
      check(job.artifacts && job.artifacts.results === true, 'artifacts.results == true');

      // 6) 下载 trace 并断言是 non-empty zip
      const tr = await fetch(`${BASE}/jobs/${job_id}/artifacts/trace`);
      check(tr.status === 200, `GET artifacts/trace -> 200 (got ${tr.status})`);
      const buf = Buffer.from(await tr.arrayBuffer());
      check(buf.length > 1000 && buf[0] === 0x50 && buf[1] === 0x4b, `trace.zip is a non-empty zip (${buf.length} bytes)`);

      // 7) results 工件可下载
      const rr = await fetch(`${BASE}/jobs/${job_id}/artifacts/results`);
      check(rr.status === 200, `GET artifacts/results -> 200 (got ${rr.status})`);
    }
  } finally {
    server.kill('SIGKILL');
  }

  console.log(failures === 0 ? 'SELFTEST PASS' : `SELFTEST FAIL (${failures} failing checks)`);
  process.exit(failures === 0 ? 0 : 1);
}

main().catch((err) => {
  console.log(`FAIL selftest crashed: ${err && err.stack ? err.stack : err}`);
  process.exit(1);
});
