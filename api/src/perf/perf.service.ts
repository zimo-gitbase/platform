/**
 * 性能域：移植 Django apps/perf/services.py。
 * - k6 协议级压测：脚本由目标参数生成，阈值（p95/错误率）判定，子进程接入；
 * - Lighthouse 只做前端性能预算：性能分对预算判定；
 * - 硬边界：目标必须命中项目白名单（host_allowed 等价）；VU/时长硬上限；
 *   引擎缺失时 status=skipped 并写明安装方式。
 * 阈值未达标自动建性能缺陷（免审批、按标题去重），与功能缺陷同一套 BUG 流转。
 */
import { Injectable } from '@nestjs/common';
import { spawn } from 'child_process';
import { existsSync, readdirSync } from 'fs';
import { homedir } from 'os';
import { join, resolve } from 'path';
import { PrismaService } from '../prisma/prisma.service';
import { hostAllowed } from '../projects-ext/security-scan';
import { whichSync } from '../projects-ext/util';
import { pyInt, pyJsonDumps } from '../codegen/text-utils';

export const MAX_VUS = 200;
export const MAX_DURATION_S = 300;
export const MIN_DURATION_S = 5;

/** platform 根目录（dist/<域> 上溯三级），与 Django parents[3] 对齐。 */
export function platformRoot(): string {
  return resolve(__dirname, '..', '..', '..');
}

export function toolsDir(): string {
  return join(platformRoot(), 'tools');
}

/** Python round()：银行家舍入（half-even），二进制双精度口径与 CPython 一致。 */
export function pyRound(x: number, digits: number): number {
  const p = 10 ** digits;
  const s = x * p;
  const f = Math.floor(s);
  const diff = s - f;
  let r: number;
  if (diff > 0.5) r = f + 1;
  else if (diff < 0.5) r = f;
  else r = f % 2 === 0 ? f : f + 1;
  return r / p;
}

/** Python str(float)：整数值浮点带 .0，其余用最短 repr（JS String 与之基本一致）。 */
export function pyFloatStr(x: number): string {
  if (Number.isInteger(x) && Math.abs(x) < 1e15) return x.toFixed(1);
  return String(x);
}

/** Python f"{x:.2%}"：乘 100 后 half-even 两位小数 + %。 */
export function pyPct(x: number): string {
  return `${pyRound(x * 100, 2).toFixed(2)}%`;
}

/** json.dumps(s)（ensure_ascii=True）：k6 脚本里嵌 URL 用。 */
function pyJsonDumpsAscii(s: string): string {
  return JSON.stringify(s).replace(/[\u0080-\uffff]/g, (c) =>
    '\\u' + c.charCodeAt(0).toString(16).padStart(4, '0'));
}

interface ProcOut { code: number | null; stdout: string; stderr: string; timedOut: boolean }

function runProc(cmd: string[], opts: { timeoutSec: number; env?: NodeJS.ProcessEnv }): Promise<ProcOut> {
  return new Promise((resolvePromise) => {
    const child = spawn(cmd[0], cmd.slice(1), {
      env: opts.env ?? process.env, stdio: ['ignore', 'pipe', 'pipe'],
    });
    let stdout = '';
    let stderr = '';
    let timedOut = false;
    const timer = setTimeout(() => { timedOut = true; child.kill('SIGKILL'); }, opts.timeoutSec * 1000);
    child.stdout?.on('data', (d) => { stdout += d.toString(); });
    child.stderr?.on('data', (d) => { stderr += d.toString(); });
    child.on('error', (err) => {
      clearTimeout(timer);
      resolvePromise({ code: null, stdout, stderr: stderr || err.message, timedOut });
    });
    child.on('close', (code) => {
      clearTimeout(timer);
      resolvePromise({ code, stdout, stderr, timedOut });
    });
  });
}

/** 极简 glob：仅支持路径段内的 * 通配（find_chrome 的模式足够）。 */
function globSegments(base: string, segments: string[]): string[] {
  if (segments.length === 0) return existsSync(base) ? [base] : [];
  const [head, ...rest] = segments;
  if (!head.includes('*')) return globSegments(join(base, head), rest);
  let entries: string[] = [];
  try {
    entries = readdirSync(base);
  } catch {
    return [];
  }
  const re = new RegExp('^' + head.split('*').map((s) => s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')).join('.*') + '$');
  const out: string[] = [];
  for (const e of entries.filter((x) => re.test(x)).sort()) {
    out.push(...globSegments(join(base, e), rest));
  }
  return out;
}

@Injectable()
export class PerfService {
  constructor(private readonly prisma: PrismaService) {}

  findK6(): string | null {
    if ('K6_BIN' in process.env) {
      const p = process.env.K6_BIN;
      return p && existsSync(p) ? p : null;
    }
    const cand = join(toolsDir(), 'k6', 'k6');
    if (existsSync(cand)) return cand;
    return whichSync('k6');
  }

  findLighthouse(): string | null {
    if ('LIGHTHOUSE_BIN' in process.env) {
      const p = process.env.LIGHTHOUSE_BIN;
      return p && existsSync(p) ? p : null;
    }
    const cand = join(toolsDir(), 'lighthouse', 'node_modules', '.bin', 'lighthouse');
    if (existsSync(cand)) return cand;
    return whichSync('lighthouse');
  }

  findChrome(): string | null {
    if (process.env.CHROME_PATH) return process.env.CHROME_PATH;
    const bases = [join(homedir(), '.cache', 'ms-playwright'),
      join(homedir(), 'Library', 'Caches', 'ms-playwright')];
    const patterns = [
      'chromium-*/chrome-linux*/chrome',
      'chromium_headless_shell-*/chrome-linux*/headless_shell',
      'chromium-*/chrome-mac*/Chromium.app/Contents/MacOS/Chromium',
      'chromium_headless_shell-*/chrome-mac*/headless_shell',
    ];
    for (const base of bases) {
      for (const pattern of patterns) {
        const hits = globSegments(base, pattern.split('/')).sort();
        if (hits.length) return hits[hits.length - 1];
      }
    }
    const macChrome = '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome';
    if (existsSync(macChrome)) return macChrome;
    return whichSync('chromium') || whichSync('google-chrome');
  }

  private clampConfig(kind: string, config: Record<string, any>): Record<string, any> {
    const cfg: Record<string, any> = { ...(config || {}) };
    if (kind === 'k6') {
      cfg.vus = Math.max(1, Math.min(MAX_VUS, pyInt(cfg.vus ?? 10)));
      cfg.duration_s = Math.max(MIN_DURATION_S, Math.min(MAX_DURATION_S, pyInt(cfg.duration_s ?? 30)));
      cfg.p95_ms = Number(cfg.p95_ms ?? 500);
      cfg.error_rate_max = Number(cfg.error_rate_max ?? 0.01);
      cfg.method = String(cfg.method ?? 'GET').toUpperCase();
    } else {
      cfg.min_score = Number(cfg.min_score ?? 90);
    }
    return cfg;
  }

  generateK6Script(targetUrl: string, cfg: Record<string, any>): string {
    const thresholds = `thresholds: { http_req_duration: ['p(95)<${cfg.p95_ms}'], `
      + `http_req_failed: ['rate<${cfg.error_rate_max}'] }`;
    const call = cfg.method === 'POST'
      ? `http.post(TARGET, '{}', { headers: { 'Content-Type': 'application/json' } })`
      : 'http.get(TARGET)';
    return `import http from 'k6/http';
import { check } from 'k6';

export const options = {
  vus: ${cfg.vus},
  duration: '${cfg.duration_s}s',
  ${thresholds},
};

const TARGET = ${pyJsonDumpsAscii(targetUrl)};

export default function () {
  const res = ${call};
  check(res, { 'status is 2xx/3xx': (r) => r.status >= 200 && r.status < 400 });
}
`;
  }

  private async nextDefectCode(projectId: number): Promise<string> {
    let n = (await this.prisma.defect.count({ where: { projectId } })) + 1;
    for (;;) {
      const code = `BUG-${String(n).padStart(3, '0')}`;
      const exists = await this.prisma.defect.findFirst({
        where: { projectId, code }, select: { id: true },
      });
      if (!exists) return code;
      n += 1;
    }
  }

  private async createPerfDefect(project: any, run: any, user: any) {
    const title = `性能不达标：${run.targetUrl}（${run.breaches.join('；').slice(0, 120)}）`;
    const existing = await this.prisma.defect.findFirst({
      where: { projectId: project.id, title, status: { notIn: ['closed', 'verified'] } },
      orderBy: { id: 'asc' },
    });
    if (existing) return { defect: existing, created: false };
    const defect = await this.prisma.defect.create({
      data: {
        projectId: project.id, code: await this.nextDefectCode(project.id), title,
        severity: 'major', reporterId: user?.id ?? null, currentVersion: 1,
      },
    });
    await this.prisma.defectVersion.create({
      data: {
        defectId: defect.id, versionNo: 1, statusSnapshot: 'new', createdById: user?.id ?? null,
        description: ('性能检查未达标。\n目标：' + run.targetUrl
          + '\n未达标项：' + run.breaches.join('；')
          + '\n指标：' + pyJsonDumps(run.metrics)),
        reproduceSteps: [`在性能页对 ${run.targetUrl} 运行 ${run.kind} 检查`,
          '查看本次运行指标与阈值', '指标超过阈值即复现'],
      },
    });
    return { defect, created: true };
  }

  private async runK6(run: any, cfg: Record<string, any>): Promise<void> {
    const binary = this.findK6();
    if (!binary) {
      run.status = 'skipped';
      run.note = '未找到 k6 引擎：请把 k6 二进制放到 platform/tools/k6/k6，'
        + '或安装到 PATH，或设置环境变量 K6_BIN 指向它';
      return;
    }
    const { mkdtempSync, writeFileSync, readFileSync, rmSync } = await import('fs');
    const { tmpdir } = await import('os');
    const td = mkdtempSync(join(tmpdir(), 'perf_k6_'));
    try {
      const scriptPath = join(td, 'script.js');
      const summaryPath = join(td, 'summary.json');
      writeFileSync(scriptPath, this.generateK6Script(run.targetUrl, cfg), 'utf-8');
      const proc = await runProc([binary, 'run', '--summary-export', summaryPath, scriptPath],
        { timeoutSec: cfg.duration_s + 90 });
      if (proc.timedOut) {
        run.status = 'error';
        run.note = 'k6 执行超时被终止';
        return;
      }
      const outputTail = (proc.stdout || '').slice(-1500) + (proc.stderr || '').slice(-500);
      if (!existsSync(summaryPath)) {
        run.status = 'error';
        run.note = 'k6 未产出汇总（退出码 ' + String(proc.code) + '）：' + outputTail;
        return;
      }
      const summary = JSON.parse(readFileSync(summaryPath, 'utf-8'));
      const m = summary.metrics || {};
      const valuesOf = (name: string) => {
        const raw = m[name] || {};
        return raw.values !== undefined && raw.values !== null ? raw.values : raw;
      };
      const durationValues = valuesOf('http_req_duration');
      const failedValues = valuesOf('http_req_failed');
      const errorRate = failedValues.rate ?? failedValues.value ?? 0;
      run.metrics = {
        p95_ms: pyRound(durationValues['p(95)'] ?? 0, 2),
        avg_ms: pyRound(durationValues.avg ?? 0, 2),
        max_ms: pyRound(durationValues.max ?? 0, 2),
        error_rate: pyRound(errorRate, 4),
        requests: valuesOf('http_reqs').count ?? 0,
        vus: cfg.vus, duration_s: cfg.duration_s,
      };
      if (run.metrics.p95_ms > cfg.p95_ms) {
        run.breaches.push(`p95 ${pyFloatStr(run.metrics.p95_ms)}ms 超过阈值 ${pyFloatStr(cfg.p95_ms)}ms`);
      }
      if (run.metrics.error_rate > cfg.error_rate_max) {
        run.breaches.push(`错误率 ${pyPct(run.metrics.error_rate)} 超过阈值 ${pyPct(cfg.error_rate_max)}`);
      }
      if (proc.code === 99 && run.breaches.length === 0) {
        run.breaches.push('k6 内置阈值未通过（退出码 99）');
      }
      run.status = run.breaches.length ? 'failed' : 'passed';
      run.note = run.breaches.length ? outputTail.slice(-800) : '全部阈值达标';
    } finally {
      rmSync(td, { recursive: true, force: true });
    }
  }

  private async runLighthouse(run: any, cfg: Record<string, any>): Promise<void> {
    const binary = this.findLighthouse();
    if (!binary) {
      run.status = 'skipped';
      run.note = '未找到 Lighthouse：在 platform/tools/lighthouse 执行 npm i lighthouse，'
        + '或安装到 PATH，或设置 LIGHTHOUSE_BIN';
      return;
    }
    const chrome = this.findChrome();
    if (!chrome) {
      run.status = 'skipped';
      run.note = '未找到 Chrome/Chromium（Lighthouse 需要）：设置 CHROME_PATH 或安装 Playwright 浏览器';
      return;
    }
    const { mkdtempSync, readFileSync, rmSync } = await import('fs');
    const { tmpdir } = await import('os');
    const td = mkdtempSync(join(tmpdir(), 'perf_lh_'));
    try {
      const outPath = join(td, 'report.json');
      const env = { ...process.env, CHROME_PATH: chrome };
      const proc = await runProc(
        [binary, run.targetUrl, '--output=json', `--output-path=${outPath}`,
          '--quiet', '--only-categories=performance',
          '--chrome-flags=--headless=new --no-sandbox --disable-gpu'],
        { timeoutSec: 180, env });
      if (proc.timedOut) {
        run.status = 'error';
        run.note = 'Lighthouse 执行超时（180s）';
        return;
      }
      if (!existsSync(outPath)) {
        run.status = 'error';
        run.note = 'Lighthouse 未产出报告（退出码 ' + String(proc.code) + '）：' + (proc.stderr || '').slice(-800);
        return;
      }
      const report = JSON.parse(readFileSync(outPath, 'utf-8'));
      const audits = report.audits || {};
      const num = (key: string) => (audits[key] || {}).numericValue ?? null;
      const score = pyRound(((report.categories || {}).performance?.score || 0) * 100, 1);
      run.metrics = {
        performance_score: score,
        lcp_ms: num('largest-contentful-paint'),
        cls: num('cumulative-layout-shift'),
        tbt_ms: num('total-blocking-time'),
        interactive_ms: num('interactive'),
      };
      if (score < cfg.min_score) {
        run.breaches.push(`性能分 ${pyFloatStr(score)} 低于预算 ${pyFloatStr(cfg.min_score)}`);
      }
      run.status = run.breaches.length ? 'failed' : 'passed';
      run.note = run.breaches.length ? '性能分低于预算' : 'Lighthouse 预算达标';
    } finally {
      rmSync(td, { recursive: true, force: true });
    }
  }

  async runPerfCheck(project: any, args: {
    kind: string; targetUrl: string; config?: Record<string, any>; user?: any;
  }): Promise<any> {
    const cfg = this.clampConfig(args.kind, args.config || {});
    const created = await this.prisma.perfRun.create({
      data: {
        projectId: project.id, kind: args.kind, targetUrl: args.targetUrl,
        config: cfg, status: 'running', metrics: {}, breaches: [],
        createdById: args.user?.id ?? null,
      },
    });
    const run: any = {
      id: created.id, projectId: project.id, kind: args.kind, targetUrl: args.targetUrl,
      config: cfg, status: 'running', metrics: {}, breaches: [], note: '',
      defectId: null as number | null, createdAt: created.createdAt,
    };
    const save = async () => {
      await this.prisma.perfRun.update({
        where: { id: run.id },
        data: {
          status: run.status, metrics: run.metrics, breaches: run.breaches,
          note: run.note, defectId: run.defectId,
        },
      });
    };
    if (!hostAllowed(project, args.targetUrl)) {
      run.status = 'skipped';
      run.note = '目标不在授权白名单内：压测/预算只允许项目 allowed_hosts 中的域名'
        + '或本机/内网测试地址';
      await save();
      return run;
    }
    if (args.kind === 'k6') await this.runK6(run, cfg);
    else await this.runLighthouse(run, cfg);
    if (run.status === 'failed' && run.breaches.length) {
      const { defect } = await this.createPerfDefect(project, run, args.user);
      run.defectId = defect.id;
      run.defect = defect;
    }
    await save();
    if (run.defectId && !run.defect) {
      run.defect = await this.prisma.defect.findUnique({ where: { id: run.defectId } });
    }
    return run;
  }

  async listRuns(projectId: number): Promise<any[]> {
    const rows = await this.prisma.perfRun.findMany({
      where: { projectId },
      orderBy: [{ createdAt: 'desc' }, { id: 'desc' }],
      take: 50,
      include: { defect: { select: { id: true, code: true } } },
    });
    return rows.map((r) => this.serialize(r));
  }

  serialize(run: any): Record<string, any> {
    return {
      id: run.id, kind: run.kind, target_url: run.targetUrl, config: run.config,
      status: run.status, metrics: run.metrics, breaches: run.breaches,
      note: run.note,
      defect: run.defectId
        ? { id: run.defectId, code: run.defect?.code }
        : null,
      created_at: run.createdAt ? new Date(run.createdAt).toISOString() : null,
    };
  }
}
