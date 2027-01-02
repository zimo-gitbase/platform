/**
 * platform-runner — TypeScript 测试执行服务
 *
 * 通过 HTTP 接收 Playwright Test 用例文件，写入独立任务目录后以子进程执行，
 * 并把状态、解析后的用例结果、trace.zip 与 results.json 暴露给平台后端（Django）调用。
 * 仅依赖 Node 内置 http 模块与 @playwright/test。
 */
import * as http from 'http';
import * as fs from 'fs';
import * as path from 'path';
import * as crypto from 'crypto';
import { spawn, spawnSync, ChildProcess } from 'child_process';
import { MATRIX_DEVICES, PAD_PRESETS, PLATFORM_DEVICE, deviceForPlatform, renderProject } from './devices';
import { handleBrowserSession } from './browser_sessions';
import { handleRuntimePreview } from './runtime_preview';
import { shutdownLocal } from './local_runtime';
import { getPinnedPlaywrightVersion, getPlaywrightChromiumUseOptions } from './browser';

const RUNNER_ROOT = path.resolve(__dirname, '..');
const WORK_ROOT = path.join(RUNNER_ROOT, 'work');
const PORT = Number(process.env.PORT || 8931);
const TOKEN = process.env.RUNNER_TOKEN || '';
const MAX_BODY_BYTES = 32 * 1024 * 1024;
const MAX_OUTPUT_KEPT = 200_000;
const OUTPUT_TAIL = 8_000;

const PW_VERSION = getPinnedPlaywrightVersion();
const PW_CLI = path.join(RUNNER_ROOT, 'node_modules', '@playwright', 'test', 'cli.js');

type JobStatus = 'queued' | 'running' | 'passed' | 'failed' | 'error';

interface TestEntry {
  title: string;
  status: 'passed' | 'failed' | 'skipped';
  duration_ms: number;
  error: string;
  project: string;
}

interface Job {
  id: string;
  dir: string;
  status: JobStatus;
  exitCode: number | null;
  output: string;
  tests: TestEntry[];
  artifacts: { trace: boolean; results: boolean };
  resultsPath: string | null;
  createdAt: string;
  finishedAt: string | null;
  timedOut: boolean;
  proc: ChildProcess | null;
}

const jobs = new Map<string, Job>();

function json(res: http.ServerResponse, code: number, body: unknown): void {
  const data = JSON.stringify(body);
  res.writeHead(code, { 'Content-Type': 'application/json; charset=utf-8' });
  res.end(data);
}

function authorized(req: http.IncomingMessage): boolean {
  if (!TOKEN) return true;
  return req.headers['authorization'] === `Bearer ${TOKEN}`;
}

/** 在 dir 下递归查找名为 name 的文件（不进入 node_modules，不跟随符号链接）。 */
function findFile(dir: string, name: string, depth = 0): string | null {
  if (depth > 8) return null;
  let entries: fs.Dirent[];
  try {
    entries = fs.readdirSync(dir, { withFileTypes: true });
  } catch {
    return null;
  }
  for (const e of entries) {
    if (e.isFile() && e.name === name) return path.join(dir, e.name);
  }
  for (const e of entries) {
    if (e.isDirectory() && e.name !== 'node_modules') {
      const found = findFile(path.join(dir, e.name), name, depth + 1);
      if (found) return found;
    }
  }
  return null;
}

export interface MatrixSpec {
  browsers: string[];
  devices: string[];
}

export const MATRIX_BROWSERS = ['chromium', 'firefox', 'webkit'];
// 设备预设（含平板 iPad Pro 11 / iPad Mini / Galaxy Tab S9 / Pixel Tablet）见 src/devices.ts
export { MATRIX_DEVICES, PAD_PRESETS, PLATFORM_DEVICE };

function defaultConfig(timeoutSeconds: number, matrix?: MatrixSpec): string {
  const hasMatrix = !!matrix && matrix.browsers.length + matrix.devices.length > 0;
  const chromiumUse = getPlaywrightChromiumUseOptions();
  const launchOptsLiteral = JSON.stringify(chromiumUse.launchOptions);
  const lines: string[] = [
    `import { defineConfig, devices } from '@playwright/test';`,
    ``,
    `export default defineConfig({`,
    `  testDir: '.',`,
    `  timeout: ${Math.max(1, Math.floor(timeoutSeconds)) * 1000},`,
    `  workers: 1,`,
    `  fullyParallel: false,`,
    `  outputDir: 'test-results',`,
    `  reporter: [['json', { outputFile: 'results.json' }], ['list']],`,
    `  use: {`,
    `    headless: ${chromiumUse.headless},`,
    `    viewport: ${JSON.stringify(chromiumUse.viewport)},`,
    `    trace: 'on',`,
    `    screenshot: 'only-on-failure',`,
    `    video: 'retain-on-failure',`,
  ];
  if (!hasMatrix) {
    lines.push(`    launchOptions: ${launchOptsLiteral},`);
  }
  lines.push(`  },`);
  if (hasMatrix && matrix) {
    lines.push(`  projects: [`);
    for (const b of matrix.browsers) {
      const useParts = [`browserName: '${b}'`];
      if (b === 'chromium') {
        useParts.push(`launchOptions: ${launchOptsLiteral}`);
      }
      lines.push(`    { name: '${b}', use: { ${useParts.join(', ')} } },`);
    }
    for (const d of matrix.devices) {
      lines.push(renderProject(d));
    }
    lines.push(`  ],`);
  }
  lines.push(`});`, ``);
  return lines.join('\n');
}

interface PwResult {
  status?: string;
  duration?: number;
  error?: { message?: string };
  errors?: Array<{ message?: string }>;
}
interface PwSpec {
  title?: string;
  tests?: Array<{ results?: PwResult[]; projectName?: string }>;
}
interface PwSuite {
  title?: string;
  specs?: PwSpec[];
  suites?: PwSuite[];
}

/** 解析 Playwright JSON 报告：suites → specs → tests → results，拍平成用例数组。 */
function parseResults(file: string): TestEntry[] {
  const out: TestEntry[] = [];
  let root: { suites?: PwSuite[] };
  try {
    root = JSON.parse(fs.readFileSync(file, 'utf8'));
  } catch {
    return out;
  }
  const walk = (suite: PwSuite, trail: string[]): void => {
    const here = suite.title ? [...trail, suite.title] : trail;
    for (const spec of suite.specs || []) {
      const title = [...here, spec.title || ''].filter(Boolean).join(' › ');
      for (const t of spec.tests || []) {
        const project = t.projectName || '';
        const results = t.results || [];
        if (!results.length) {
          out.push({ title, status: 'skipped', duration_ms: 0, error: '', project });
          continue;
        }
        const r = results[results.length - 1];
        const status: TestEntry['status'] =
          r.status === 'passed' ? 'passed' : r.status === 'skipped' ? 'skipped' : 'failed';
        const error = (r.error && r.error.message) || (r.errors && r.errors[0] && r.errors[0].message) || '';
        out.push({ title, status, duration_ms: Math.round(r.duration || 0), error: String(error), project });
      }
    }
    for (const child of suite.suites || []) walk(child, here);
  };
  for (const s of root.suites || []) walk(s, []);
  return out;
}

function appendOutput(job: Job, chunk: Buffer): void {
  job.output += chunk.toString('utf8');
  if (job.output.length > MAX_OUTPUT_KEPT) {
    job.output = job.output.slice(-MAX_OUTPUT_KEPT);
  }
}

function finishJob(job: Job, exitCode: number | null, spawnError: Error | null): void {
  job.exitCode = exitCode;
  job.finishedAt = new Date().toISOString();
  job.proc = null;

  // 定位并解析 results.json
  const direct = path.join(job.dir, 'results.json');
  job.resultsPath = fs.existsSync(direct) ? direct : findFile(job.dir, 'results.json');
  job.artifacts.results = !!job.resultsPath;
  if (job.resultsPath) {
    job.tests = parseResults(job.resultsPath);
  }

  // 定位 trace.zip（Playwright 写在 test-results/<用例目录>/trace.zip），复制一份到任务根目录
  const traceTarget = path.join(job.dir, 'trace.zip');
  let traceFound = fs.existsSync(traceTarget) ? traceTarget : null;
  if (!traceFound) {
    traceFound =
      findFile(path.join(job.dir, 'test-results'), 'trace.zip') || findFile(job.dir, 'trace.zip');
    if (traceFound && traceFound !== traceTarget) {
      try {
        fs.copyFileSync(traceFound, traceTarget);
      } catch {
        /* 复制失败不影响主流程，artifacts.trace 仍按源文件判定 */
      }
    }
  }
  job.artifacts.trace = !!traceFound;

  if (spawnError) {
    job.status = 'error';
    job.output += `\n[runner] failed to start playwright: ${spawnError.message}\n`;
  } else if (job.timedOut) {
    job.status = 'failed';
  } else if (exitCode === 0) {
    job.status = 'passed';
  } else {
    job.status = 'failed';
  }
}

function runJob(job: Job, timeoutSeconds: number, env: Record<string, string>): void {
  job.status = 'running';
  const proc = spawn(process.execPath, [PW_CLI, 'test'], {
    cwd: job.dir,
    env: { ...process.env, ...env },
    detached: true,
    stdio: ['ignore', 'pipe', 'pipe'],
  });
  job.proc = proc;

  const killer = setTimeout(() => {
    job.timedOut = true;
    appendOutput(
      job,
      Buffer.from(`\n[runner] timeout after ${timeoutSeconds}s — killing test process\n`),
    );
    try {
      if (proc.pid) process.kill(-proc.pid, 'SIGKILL');
    } catch {
      try {
        proc.kill('SIGKILL');
      } catch {
        /* 进程可能已退出 */
      }
    }
  }, Math.max(1, timeoutSeconds) * 1000);

  proc.stdout?.on('data', (c: Buffer) => appendOutput(job, c));
  proc.stderr?.on('data', (c: Buffer) => appendOutput(job, c));
  proc.on('error', (err) => {
    clearTimeout(killer);
    finishJob(job, null, err);
  });
  proc.on('close', (code) => {
    clearTimeout(killer);
    finishJob(job, code, null);
  });
}

interface JobFile {
  path: string;
  content: string;
}

function handleCreateJob(req: http.IncomingMessage, res: http.ServerResponse): void {
  const chunks: Buffer[] = [];
  let size = 0;
  req.on('data', (c: Buffer) => {
    size += c.length;
    if (size > MAX_BODY_BYTES) {
      json(res, 413, { error: 'request body too large' });
      req.destroy();
      return;
    }
    chunks.push(c);
  });
  req.on('end', () => {
    let body: { files?: JobFile[]; timeout_seconds?: number; env?: Record<string, string>;
                platform?: string;
                matrix?: { browsers?: string[]; devices?: string[]; platform?: string } };
    try {
      body = JSON.parse(Buffer.concat(chunks).toString('utf8'));
    } catch {
      json(res, 400, { error: 'invalid JSON body' });
      return;
    }
    const files = body.files;
    if (!Array.isArray(files) || files.length === 0) {
      json(res, 400, { error: 'files must be a non-empty array' });
      return;
    }
    for (const f of files) {
      if (!f || typeof f.path !== 'string' || typeof f.content !== 'string' || !f.path) {
        json(res, 400, { error: 'each file needs string path and content' });
        return;
      }
      if (path.isAbsolute(f.path)) {
        json(res, 400, { error: `absolute file path not allowed: ${f.path}` });
        return;
      }
    }

    const timeoutSeconds =
      typeof body.timeout_seconds === 'number' && body.timeout_seconds > 0
        ? Math.floor(body.timeout_seconds)
        : 180;
    const env: Record<string, string> = {};
    if (body.env && typeof body.env === 'object') {
      for (const [k, v] of Object.entries(body.env)) env[k] = String(v);
    }

    const id = 'job_' + crypto.randomBytes(8).toString('hex');
    const dir = path.join(WORK_ROOT, id);
    fs.mkdirSync(dir, { recursive: true });

    try {
      for (const f of files) {
        const resolved = path.resolve(dir, f.path);
        if (resolved !== dir && !resolved.startsWith(dir + path.sep)) {
          json(res, 400, { error: `file path escapes job dir: ${f.path}` });
          return;
        }
        fs.mkdirSync(path.dirname(resolved), { recursive: true });
        fs.writeFileSync(resolved, f.content, 'utf8');
      }
    } catch (err) {
      json(res, 500, { error: `failed to write files: ${(err as Error).message}` });
      return;
    }

    const hasConfig = files.some((f) => {
      const base = path.basename(f.path);
      return base === 'playwright.config.ts' || base === 'playwright.config.js';
    });
    if (!hasConfig) {
      // platform:pad（iPad 横屏等用例标签）→ 平板设备预设；显式 devices 优先
      const requestedPlatform = String(body.platform || body.matrix?.platform || '').trim();
      let devices = (body.matrix?.devices || []).filter((d) => MATRIX_DEVICES.includes(d));
      if (devices.length === 0) {
        const auto = deviceForPlatform(requestedPlatform);
        if (auto) devices = [auto];
      }
      const matrix: MatrixSpec = {
        browsers: (body.matrix?.browsers || []).filter((b) => MATRIX_BROWSERS.includes(b)),
        devices,
      };
      const hasMatrix = matrix.browsers.length + matrix.devices.length > 0;
      fs.writeFileSync(path.join(dir, 'playwright.config.ts'),
                       defaultConfig(timeoutSeconds, hasMatrix ? matrix : undefined), 'utf8');
    }

    // 让任务文件能解析到本服务安装的 @playwright/test
    const nmLink = path.join(dir, 'node_modules');
    if (!fs.existsSync(nmLink)) {
      try {
        fs.symlinkSync(path.join(RUNNER_ROOT, 'node_modules'), nmLink, 'junction');
      } catch {
        /* 链接失败时依赖 Playwright 自身的解析兜底 */
      }
    }

    const job: Job = {
      id,
      dir,
      status: 'queued',
      exitCode: null,
      output: '',
      tests: [],
      artifacts: { trace: false, results: false },
      resultsPath: null,
      createdAt: new Date().toISOString(),
      finishedAt: null,
      timedOut: false,
      proc: null,
    };
    jobs.set(id, job);
    json(res, 202, { job_id: id });
    runJob(job, timeoutSeconds, env);
  });
}

const TSC_CLI = path.join(RUNNER_ROOT, 'node_modules', 'typescript', 'bin', 'tsc');

interface Diagnostic {
  file: string;
  line: number;
  col: number;
  code: string;
  message: string;
}

/** 静态门禁检查：把提交的 TS 文件放进临时目录跑 tsc --strict --noEmit，
 * 返回结构化诊断。供平台在生成代码入库前拦截类型错误（不启动浏览器，秒级）。 */
function handleCheck(req: http.IncomingMessage, res: http.ServerResponse): void {
  const chunks: Buffer[] = [];
  let size = 0;
  req.on('data', (c: Buffer) => {
    size += c.length;
    if (size > MAX_BODY_BYTES) {
      json(res, 413, { error: 'request body too large' });
      req.destroy();
      return;
    }
    chunks.push(c);
  });
  req.on('end', () => {
    let body: { files?: JobFile[] };
    try {
      body = JSON.parse(Buffer.concat(chunks).toString('utf8'));
    } catch {
      json(res, 400, { error: 'invalid JSON body' });
      return;
    }
    const files = body.files;
    if (!Array.isArray(files) || files.length === 0) {
      json(res, 400, { error: 'files must be a non-empty array' });
      return;
    }
    for (const f of files) {
      if (!f || typeof f.path !== 'string' || typeof f.content !== 'string' || !f.path
          || path.isAbsolute(f.path)) {
        json(res, 400, { error: 'each file needs a relative string path and string content' });
        return;
      }
    }
    const dir = path.join(WORK_ROOT, 'check_' + crypto.randomBytes(8).toString('hex'));
    fs.mkdirSync(dir, { recursive: true });
    try {
      for (const f of files) {
        const resolved = path.resolve(dir, f.path);
        if (resolved !== dir && !resolved.startsWith(dir + path.sep)) {
          json(res, 400, { error: `file path escapes check dir: ${f.path}` });
          return;
        }
        fs.mkdirSync(path.dirname(resolved), { recursive: true });
        fs.writeFileSync(resolved, f.content, 'utf8');
      }
      const nmLink = path.join(dir, 'node_modules');
      if (!fs.existsSync(nmLink)) {
        try {
          fs.symlinkSync(path.join(RUNNER_ROOT, 'node_modules'), nmLink, 'junction');
        } catch { /* 链接失败则 tsc 找不到模块，会以诊断形式返回 */ }
      }
      const tsconfig = {
        compilerOptions: {
          strict: true, noEmit: true, skipLibCheck: true, esModuleInterop: true,
          module: 'commonjs', moduleResolution: 'node', target: 'ES2022', types: ['node'],
        },
        include: ['**/*.ts'],
        exclude: ['node_modules'],
      };
      fs.writeFileSync(path.join(dir, 'tsconfig.check.json'), JSON.stringify(tsconfig), 'utf8');
      const proc = spawnSync(process.execPath, [TSC_CLI, '-p', 'tsconfig.check.json'], {
        cwd: dir, encoding: 'utf8', timeout: 60_000,
      });
      const output = `${proc.stdout || ''}${proc.stderr || ''}`;
      const diagnostics: Diagnostic[] = [];
      const re = /^(.+?)\((\d+),(\d+)\): error (TS\d+): (.+)$/;
      for (const line of output.split('\n')) {
        const m = re.exec(line.trim());
        if (m) {
          diagnostics.push({
            file: path.relative(dir, path.resolve(dir, m[1])),
            line: Number(m[2]), col: Number(m[3]), code: m[4], message: m[5],
          });
        }
      }
      if (proc.status !== 0 && diagnostics.length === 0 && output.trim()) {
        diagnostics.push({ file: '', line: 0, col: 0, code: 'TSC', message: output.trim().slice(0, 2000) });
      }
      json(res, 200, { ok: diagnostics.length === 0, diagnostics });
    } finally {
      try {
        fs.rmSync(dir, { recursive: true, force: true });
      } catch { /* 临时目录清理失败不影响结果 */ }
    }
  });
}

/* ---------------- 爬取任务（迁移第二步：元素抓取爬虫 TS 化） ---------------- */

const CRAWL_JS = path.join(RUNNER_ROOT, 'dist', 'crawl.js');
const MAX_CRAWL_EVENTS = 5000;

type CrawlStatus = 'running' | 'done' | 'error';

interface Crawl {
  id: string;
  dir: string;
  cfgPath: string;
  status: CrawlStatus;
  events: unknown[];
  error: string;
  stderrTail: string;
  cancelled: boolean;
  proc: ChildProcess | null;
}

const crawls = new Map<string, Crawl>();

function cleanupCrawl(crawl: Crawl): void {
  try {
    fs.rmSync(crawl.dir, { recursive: true, force: true });
  } catch { /* 临时目录清理失败不影响结果 */ }
}

function runCrawl(crawl: Crawl): void {
  const proc = spawn(process.execPath, [CRAWL_JS, crawl.cfgPath], {
    env: { ...process.env },
    stdio: ['ignore', 'pipe', 'pipe'],
  });
  crawl.proc = proc;
  let buf = '';
  const pushLine = (line: string): void => {
    const trimmed = line.trim();
    if (!trimmed) return;
    try {
      const ev = JSON.parse(trimmed);
      if (crawl.events.length < MAX_CRAWL_EVENTS) crawl.events.push(ev);
      if (ev && typeof ev === 'object' && typeof (ev as { error?: unknown }).error === 'string'
          && !crawl.error) {
        crawl.error = (ev as { error: string }).error; // 爬虫顶层错误事件，作为失败原因候选
      }
    } catch {
      /* 解析失败的行跳过（协议外的输出不进事件流） */
    }
  };
  proc.stdout?.on('data', (c: Buffer) => {
    buf += c.toString('utf8');
    let idx = buf.indexOf('\n');
    while (idx >= 0) {
      pushLine(buf.slice(0, idx));
      buf = buf.slice(idx + 1);
      idx = buf.indexOf('\n');
    }
  });
  proc.stderr?.on('data', (c: Buffer) => {
    crawl.stderrTail = (crawl.stderrTail + c.toString('utf8')).slice(-2000);
  });
  proc.on('error', (err) => {
    crawl.proc = null;
    crawl.status = 'error';
    crawl.error = crawl.error || `failed to start crawl: ${err.message}`;
    cleanupCrawl(crawl);
  });
  proc.on('close', (code) => {
    if (buf.trim()) pushLine(buf);
    crawl.proc = null;
    if (code === 0) {
      crawl.status = 'done';
      crawl.error = '';
    } else {
      crawl.status = 'error';
      if (!crawl.error) {
        crawl.error = crawl.stderrTail.trim().split('\n').pop()
          || `crawl process exited with code ${code}`;
      }
    }
    cleanupCrawl(crawl);
  });
}

function handleCreateCrawl(req: http.IncomingMessage, res: http.ServerResponse): void {
  const chunks: Buffer[] = [];
  let size = 0;
  req.on('data', (c: Buffer) => {
    size += c.length;
    if (size > MAX_BODY_BYTES) {
      json(res, 413, { error: 'request body too large' });
      req.destroy();
      return;
    }
    chunks.push(c);
  });
  req.on('end', () => {
    let body: { config?: Record<string, unknown> };
    try {
      body = JSON.parse(Buffer.concat(chunks).toString('utf8'));
    } catch {
      json(res, 400, { error: 'invalid JSON body' });
      return;
    }
    const config = body.config;
    if (!config || typeof config !== 'object' || typeof config.start_url !== 'string'
        || !config.start_url) {
      json(res, 400, { error: 'config with start_url is required' });
      return;
    }
    if (!fs.existsSync(CRAWL_JS)) {
      json(res, 500, { error: 'crawl.js not built; run npm run build first' });
      return;
    }
    const id = 'crawl_' + crypto.randomBytes(8).toString('hex');
    const dir = path.join(WORK_ROOT, id);
    fs.mkdirSync(dir, { recursive: true });
    const cfgPath = path.join(dir, 'crawl-config.json');
    try {
      fs.writeFileSync(cfgPath, JSON.stringify(config), 'utf8');
    } catch (err) {
      json(res, 500, { error: `failed to write crawl config: ${(err as Error).message}` });
      return;
    }
    const crawl: Crawl = {
      id, dir, cfgPath, status: 'running', events: [], error: '', stderrTail: '',
      cancelled: false, proc: null,
    };
    crawls.set(id, crawl);
    json(res, 202, { crawl_id: id });
    runCrawl(crawl);
  });
}

function crawlView(crawl: Crawl): unknown {
  return {
    status: crawl.cancelled ? 'cancelled' : crawl.status,
    events: crawl.events,
    error: crawl.error,
  };
}

function handleCancelCrawl(crawl: Crawl, res: http.ServerResponse): void {
  if (crawl.proc) {
    crawl.cancelled = true;
    crawl.status = 'error';
    crawl.error = crawl.error || 'cancelled';
    try {
      crawl.proc.kill('SIGKILL');
    } catch { /* 进程可能已退出 */ }
    cleanupCrawl(crawl);
  }
  json(res, 200, { ok: true });
}

function jobView(job: Job): unknown {
  return {
    job_id: job.id,
    status: job.status,
    exit_code: job.exitCode,
    output: job.output.slice(-OUTPUT_TAIL),
    tests: job.tests,
    artifacts: job.artifacts,
    created_at: job.createdAt,
    finished_at: job.finishedAt,
  };
}

const server = http.createServer((req, res) => {
  const url = new URL(req.url || '/', 'http://localhost');
  const parts = url.pathname.split('/').filter(Boolean);

  if (req.method === 'GET' && url.pathname === '/health') {
    json(res, 200, { ok: true, service: 'platform-runner', playwright: PW_VERSION });
    return;
  }

  if (!authorized(req)) {
    json(res, 401, { error: 'unauthorized' });
    return;
  }

  if (parts[0] === 'runtime-previews') {
    void handleRuntimePreview(req,res,parts,!!TOKEN);
    return;
  }
  if (parts[0] === 'browser-sessions') {
    void handleBrowserSession(req,res,parts,!!TOKEN);
    return;
  }

  if (req.method === 'GET' && url.pathname === '/presets') {
    json(res, 200, {
      browsers: MATRIX_BROWSERS,
      devices: MATRIX_DEVICES,
      pads: PAD_PRESETS,
      platform_map: PLATFORM_DEVICE,
    });
    return;
  }

  if (req.method === 'POST' && url.pathname === '/jobs') {
    handleCreateJob(req, res);
    return;
  }

  if (req.method === 'POST' && url.pathname === '/check') {
    handleCheck(req, res);
    return;
  }

  if (req.method === 'POST' && url.pathname === '/crawl') {
    handleCreateCrawl(req, res);
    return;
  }

  if (parts[0] === 'crawl' && parts.length >= 2) {
    const crawl = crawls.get(parts[1]);
    if (!crawl) {
      json(res, 404, { error: 'crawl not found' });
      return;
    }
    if (req.method === 'GET' && parts.length === 2) {
      json(res, 200, crawlView(crawl));
      return;
    }
    if (req.method === 'POST' && parts.length === 3 && parts[2] === 'cancel') {
      handleCancelCrawl(crawl, res);
      return;
    }
  }

  if (req.method === 'GET' && parts[0] === 'jobs' && parts.length >= 2) {
    const job = jobs.get(parts[1]);
    if (!job) {
      json(res, 404, { error: 'job not found' });
      return;
    }
    if (parts.length === 2) {
      json(res, 200, jobView(job));
      return;
    }
    if (parts.length === 4 && parts[2] === 'artifacts' && parts[3] === 'trace') {
      const tracePath = path.join(job.dir, 'trace.zip');
      const found = fs.existsSync(tracePath) ? tracePath : findFile(job.dir, 'trace.zip');
      if (!found) {
        json(res, 404, { error: 'no trace artifact for this job' });
        return;
      }
      const data = fs.readFileSync(found);
      res.writeHead(200, {
        'Content-Type': 'application/zip',
        'Content-Disposition': `attachment; filename="trace-${job.id}.zip"`,
        'Content-Length': data.length,
      });
      res.end(data);
      return;
    }
    if (parts.length === 4 && parts[2] === 'artifacts' && parts[3] === 'results') {
      const rp = job.resultsPath && fs.existsSync(job.resultsPath) ? job.resultsPath : null;
      if (!rp) {
        json(res, 404, { error: 'no results artifact for this job' });
        return;
      }
      const data = fs.readFileSync(rp);
      res.writeHead(200, { 'Content-Type': 'application/json', 'Content-Length': data.length });
      res.end(data);
      return;
    }
  }

  json(res, 404, { error: 'not found' });
});

fs.mkdirSync(WORK_ROOT, { recursive: true });
server.listen(PORT, () => {
  console.log(`platform-runner listening on http://127.0.0.1:${PORT} (playwright ${PW_VERSION})`);
});

function shutdownRunner(signal: NodeJS.Signals): void {
  shutdownLocal();
  for (const job of jobs.values()) {
    if (job.proc?.pid) {
      try {
        process.kill(-job.proc.pid, 'SIGKILL');
      } catch {
        try {
          job.proc.kill('SIGKILL');
        } catch {
          /* 已退出 */
        }
      }
    }
  }
  server.close(() => process.exit(signal === 'SIGINT' ? 130 : 143));
  setTimeout(() => process.exit(signal === 'SIGINT' ? 130 : 143), 500).unref();
}
process.once('SIGINT', () => shutdownRunner('SIGINT'));
process.once('SIGTERM', () => shutdownRunner('SIGTERM'));
