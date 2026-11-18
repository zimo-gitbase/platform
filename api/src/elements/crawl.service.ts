/**
 * 自动抓取编排（移植 Django apps/elements/crawler.py，任务化 + 流式进度）。
 *
 * POST 只负责校验并创建 CrawlJob、立即返回 job_id；真正的抓取在后台异步跑：
 * 逐页消费爬虫事件，每抓完一页就立刻入库并把进度事件写入任务记录，
 * 前端通过 SSE 流（或轮询快照）实时看到进度。支持总超时与手动停止。
 *
 * 执行体有两种：优先经 runner 的 TS 爬虫（/crawl 端点，与本地
 * crawl_runner.py 同一 JSONL 事件协议、同一入库契约）；runner 未配置/
 * 不可达时自动回退本地 Python 爬虫子进程（spawn Django 树里的
 * backend/apps/elements/crawl_runner.py），两路共用同一套入库/收尾逻辑。
 * 进程句柄按 jobId 在内存注册表管理；服务重启后状态以 DB 快照为准。
 */
import { Injectable } from '@nestjs/common';
import { spawn, ChildProcess } from 'child_process';
import { createInterface } from 'readline';
import {
  promises as fsp, closeSync, openSync, readFileSync,
} from 'fs';
import { tmpdir } from 'os';
import { join, resolve } from 'path';
import { PrismaService } from '../prisma/prisma.service';
import { notFound } from '../testcases/testcases.service';
import { provision, provisionStatus, pythonBin } from '../executions/provision';
import { ElementsService } from './elements.service';
import { hostAllowed, structuralKey } from './elements.helpers';
import * as tsCrawl from './ts-crawl';

/** Django 爬虫脚本目录：env 覆盖优先，默认按 api 与 backend 同级布局推导。 */
export function elementsPyDir(): string {
  if (process.env.PLATFORM_ELEMENTS_PY_DIR) return process.env.PLATFORM_ELEMENTS_PY_DIR;
  return resolve(__dirname, '../../../backend/apps/elements');
}

interface LocalJob {
  id: number;
  projectId: number;
  status: string;
  startUrl: string;
  timeoutSeconds: number;
  currentUrl: string;
  pagesDone: number;
  elementsDone: number;
  loginPerformed: boolean;
  errors: any[];
  events: any[];
  message: string;
  cancelRequested: boolean;
  finishedAt: Date | null;
  createdAt: Date;
}

interface RunState {
  pendingShot: any;
  summary: Record<string, any>;
  finalError: string;
}

const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));

function isLockError(exc: any): boolean {
  const msg = String(exc?.message ?? exc ?? '');
  return msg.includes('locked') || msg.includes('SQLITE_BUSY')
    || exc?.code === 'P2034' || msg.includes('write conflict');
}

@Injectable()
export class CrawlService {
  /** jobId -> 子进程 / TS crawl_id（仅内存注册，重启后以 DB 快照为准）。 */
  private readonly registry = new Map<number, { proc?: ChildProcess; crawlId?: string }>();

  constructor(
    private readonly prisma: PrismaService,
    private readonly elements: ElementsService,
  ) {}

  /** 与 Django job_snapshot 逐项一致的快照结构。 */
  jobSnapshot(job: {
    id: number; status: string; startUrl: string; currentUrl: string;
    pagesDone: number; elementsDone: number; loginPerformed: boolean;
    errors: any; message: string; timeoutSeconds: number; events: any;
    createdAt: Date | null; finishedAt: Date | null;
  }) {
    return {
      job_id: job.id, status: job.status, start_url: job.startUrl,
      current_url: job.currentUrl, pages_done: job.pagesDone,
      elements_done: job.elementsDone, login_performed: job.loginPerformed,
      errors: job.errors ?? [], message: job.message,
      timeout_seconds: job.timeoutSeconds, events: job.events ?? [],
      created_at: job.createdAt ? job.createdAt.toISOString() : '',
      finished_at: job.finishedAt ? job.finishedAt.toISOString() : '',
    };
  }

  async getJobOr404(projectId: number, jobId: number) {
    const job = await this.prisma.crawlJob.findFirst({
      where: { id: jobId, projectId },
    });
    if (!job) throw notFound();
    return job;
  }

  /**
   * 发起抓取：校验白名单 -> 建任务 -> 后台执行（TS 优先、Python 回退）。
   * 返回值与 Django start_crawl 一致：{ok, job_id, status} 或 {ok:false, error}。
   */
  async startCrawl(
    project: { id: number; allowedHosts?: any },
    startUrl: string,
    maxPages: number,
    maxDepth: number,
    username: string,
    password: string,
    timeoutSeconds: number,
  ): Promise<Record<string, any>> {
    if (!startUrl) {
      return { ok: false, error: 'start_url 必填：被测系统的入口地址' };
    }
    if (!hostAllowed(project, startUrl)) {
      return {
        ok: false,
        error: '目标不在授权白名单内：本机/内网地址可直接抓，公网域名请先加到项目白名单（allowed_hosts）',
      };
    }
    const timeout = Math.max(5, Math.min(timeoutSeconds || 300, 1800));
    const job = await this.prisma.crawlJob.create({
      data: {
        projectId: project.id, startUrl,
        maxPages: Math.max(1, Math.min(maxPages || 30, 100)),
        timeoutSeconds: timeout, errors: [], events: [],
      },
    });
    const dir = elementsPyDir();
    const cfg: Record<string, any> = {
      start_url: startUrl, max_pages: job.maxPages,
      max_depth: Math.max(0, Math.min(maxDepth || 3, 5)),
      extract_js: join(dir, 'extract.js'),
      clickables_js: join(dir, 'clickables.js'),
      username, password,
    };
    try { // TS 爬虫直接吃源码（不依赖两端文件路径一致）；本地爬虫仍走路径字段
      cfg.extract_js_source = readFileSync(join(dir, 'extract.js'), 'utf-8');
      cfg.clickables_js_source = readFileSync(join(dir, 'clickables.js'), 'utf-8');
    } catch {
      /* 与 Django 的 except OSError: pass 一致 */
    }
    const useTs = await tsCrawl.available();
    const run = useTs ? this.runJobTs(job.id, cfg) : this.runJobPy(job.id, cfg);
    void run.catch(() => { /* 后台任务异常已在内部收尾，这里只防未处理拒绝 */ });
    return { ok: true, job_id: job.id, status: job.status };
  }

  /** 手动停止：只置 cancel_requested，后台循环据此收尾（与 Django 一致）。 */
  async cancelCrawl(projectId: number, jobId: number): Promise<Record<string, any>> {
    const job = await this.getJobOr404(projectId, jobId);
    if (job.status !== 'running') {
      return { ok: false, error: `任务已结束（${job.status}），无需停止` };
    }
    await this.saveWithRetry(() =>
      this.prisma.crawlJob.update({
        where: { id: job.id }, data: { cancelRequested: true },
      }));
    return { ok: true, job_id: job.id, status: 'cancelling' };
  }

  // ---------- 内部：带锁重试的 DB 写入（对齐 Django _save_with_retry/_db_call） ----------

  private async saveWithRetry<T>(fn: () => Promise<T>): Promise<T> {
    for (let attempt = 0; ; attempt++) {
      try {
        return await fn();
      } catch (exc) {
        if (!isLockError(exc) || attempt >= 5) throw exc;
        await sleep(250 * (attempt + 1));
      }
    }
  }

  private async dbCall<T>(fn: () => Promise<T>): Promise<T> {
    for (let attempt = 0; ; attempt++) {
      try {
        return await fn();
      } catch (exc) {
        if (!isLockError(exc) || attempt >= 7) throw exc;
        await sleep(300 * (attempt + 1));
      }
    }
  }

  private toLocal(row: any): LocalJob {
    return {
      id: row.id, projectId: row.projectId, status: row.status,
      startUrl: row.startUrl, timeoutSeconds: row.timeoutSeconds,
      currentUrl: row.currentUrl, pagesDone: row.pagesDone,
      elementsDone: row.elementsDone, loginPerformed: row.loginPerformed,
      errors: Array.isArray(row.errors) ? row.errors : [],
      events: Array.isArray(row.events) ? row.events : [],
      message: row.message, cancelRequested: row.cancelRequested,
      finishedAt: row.finishedAt, createdAt: row.createdAt,
    };
  }

  private async loadLocal(jobId: number): Promise<LocalJob> {
    const row = await this.prisma.crawlJob.findUnique({ where: { id: jobId } });
    return this.toLocal(row);
  }

  /** 保存前先回读 cancel_requested，避免用旧值覆盖掉用户的停止请求。 */
  private async persist(job: LocalJob): Promise<void> {
    try {
      const fresh = await this.prisma.crawlJob.findUnique({
        where: { id: job.id }, select: { cancelRequested: true },
      });
      if (fresh) job.cancelRequested = fresh.cancelRequested;
    } catch { /* 回读失败不阻断保存（与 Django 一致） */ }
    await this.saveWithRetry(() =>
      this.prisma.crawlJob.update({
        where: { id: job.id },
        data: {
          status: job.status, currentUrl: job.currentUrl,
          pagesDone: job.pagesDone, elementsDone: job.elementsDone,
          loginPerformed: job.loginPerformed, errors: job.errors as any,
          events: job.events as any, message: job.message,
          finishedAt: job.finishedAt,
        },
      }));
  }

  private appendEvent(job: LocalJob, event: Record<string, any>): void {
    job.events = [...job.events, event].slice(-1000);
  }

  private async stage(job: LocalJob, text: string): Promise<void> {
    this.appendEvent(job, { type: 'stage', text });
    await this.persist(job);
  }

  private async finish(job: LocalJob, status: string, message: string): Promise<void> {
    job.status = status;
    job.message = String(message).slice(0, 500);
    job.finishedAt = new Date();
    this.appendEvent(job, {
      type: status, message: job.message,
      pages: job.pagesDone, elements: job.elementsDone,
    });
    await this.saveWithRetry(() => this.persistInner(job));
  }

  private async persistInner(job: LocalJob): Promise<void> {
    await this.prisma.crawlJob.update({
      where: { id: job.id },
      data: {
        status: job.status, currentUrl: job.currentUrl,
        pagesDone: job.pagesDone, elementsDone: job.elementsDone,
        loginPerformed: job.loginPerformed, errors: job.errors as any,
        events: job.events as any, message: job.message,
        finishedAt: job.finishedAt,
      },
    });
  }

  // ---------- 内部：事件入库（TS/Python 两路共用，对齐 _handle_payload） ----------

  private async handlePayload(
    job: LocalJob, projectId: number, payload: any, state: RunState,
  ): Promise<void> {
    if (!payload || typeof payload !== 'object') return;
    if ('__visiting__' in payload) {
      state.pendingShot = null; // 新视图开始访问，上一张未挂载的截图作废
      job.currentUrl = payload.__visiting__;
      this.appendEvent(job, {
        type: 'visiting', url: job.currentUrl, view: payload.__view__ ?? '',
      });
      await this.persist(job);
    } else if ('__shot__' in payload) {
      state.pendingShot = payload; // 挂到紧随其后的视图 payload 上
    } else if ('__stage__' in payload) {
      await this.stage(job, payload.__stage__);
    } else if ('__summary__' in payload) {
      state.summary = payload.__summary__;
    } else if ('error' in payload) {
      state.finalError = String(payload.error);
    } else {
      // 存储身份用「网址 + 点击路径」（结构身份）：内容小改动时重抓是原地更新
      // 同一视图，不会因正文签名变化不断生出新页面；签名只用于单次探索内去重。
      const key = structuralKey(payload.url ?? '', payload.click_path);
      let count: number;
      try {
        count = await this.dbCall(() => this.elements.upsertPageElements(
          { id: projectId }, payload.url ?? '', payload.title ?? '',
          Array.isArray(payload.elements) ? payload.elements : [],
          {
            name: payload.view_name ?? '', pageKey: key,
            clickPath: payload.click_path, source: 'crawl',
          }));
        if (state.pendingShot) {
          const shot = state.pendingShot;
          await this.dbCall(() => this.elements.setPageShot(
            { id: projectId }, key, shot.image ?? '', shot.vp ?? []));
          state.pendingShot = null;
        }
      } catch (exc: any) {
        // 单页入库失败只记下这一页，继续抓后面的，不整单报废
        job.errors = [...job.errors, `入库失败（${payload.view_name ?? ''}）：${exc?.message ?? exc}`];
        this.appendEvent(job, { type: 'error', message: `入库失败：${exc?.message ?? exc}` });
        await this.persist(job);
        return;
      }
      job.pagesDone += 1;
      job.elementsDone += count;
      job.currentUrl = payload.url ?? '';
      this.appendEvent(job, {
        type: 'page', url: job.currentUrl, view: payload.view_name ?? '',
        title: payload.title ?? '', count,
        pages_done: job.pagesDone, elements_done: job.elementsDone,
      });
      await this.persist(job);
    }
  }

  /** 两种执行体共用的收尾判定：取消 > 超时 > 零页报错 > 完成。 */
  private async finishFromOutcome(
    job: LocalJob, state: RunState,
    opts: { cancelled?: boolean; timedOut?: boolean; extraError?: string } = {},
  ): Promise<void> {
    const summary = state.summary || {};
    job.loginPerformed = Boolean(summary.login_performed);
    job.errors = Array.isArray(summary.errors) ? summary.errors : [];
    if (opts.cancelled) {
      await this.finish(job, 'cancelled',
        `已停止：保留已抓到的 ${job.pagesDone} 页 / ${job.elementsDone} 个元素`);
    } else if (opts.timedOut) {
      await this.finish(job, 'timeout',
        `抓取超时（${job.timeoutSeconds} 秒）：已保存 ${job.pagesDone} 页 / `
        + `${job.elementsDone} 个元素，可缩小页数或加大超时后重试`);
    } else if (job.pagesDone === 0 && job.errors.length) {
      await this.finish(job, 'error', `抓取失败：${job.errors[0]}`);
    } else if (job.pagesDone === 0 && (state.finalError || opts.extraError)) {
      await this.finish(job, 'error',
        `抓取失败：${state.finalError || opts.extraError}`);
    } else {
      await this.finish(job, 'done',
        `抓取完成：共 ${job.pagesDone} 页，入库 ${job.elementsDone} 个元素`
        + (job.loginPerformed ? '（已自动登录）' : ''));
    }
  }

  private async finishErrorIfRunning(jobId: number, exc: any): Promise<void> {
    try {
      const job = await this.loadLocal(jobId);
      if (job.status === 'running') {
        await this.finish(job, 'error', `抓取异常：${String(exc?.message ?? exc).slice(0, 200)}`);
      }
    } catch { /* 编排层兜底失败不再外抛 */ }
  }

  // ---------- 执行体一：本地 Python 爬虫子进程（对齐 _run_job） ----------

  private async runJobPy(jobId: number, cfg: Record<string, any>): Promise<void> {
    let proc: ChildProcess | null = null;
    let cfgPath = '';
    let errPath = '';
    let errFd: number | null = null;
    try {
      const job = await this.loadLocal(jobId);
      const projectId = job.projectId;
      await this.stage(job, '任务已启动，正在检查浏览器环境…');
      // 超时是整个任务的总时长上限：环境补齐与抓取共用同一个截止时间
      const deadline = Date.now() + job.timeoutSeconds * 1000;
      const st = await provisionStatus();
      if (!(st.playwright && st.chromium)) {
        await this.stage(job, '浏览器环境不完整，正在自动补齐（首次需下载约 300MB，请耐心等待）…');
        let settled = false;
        let result: any = { all_ok: false };
        const provPromise = (async () => {
          try {
            result = await provision();
          } catch (exc: any) {
            result = { all_ok: false, error: String(exc?.message ?? exc) };
          }
          settled = true;
        })();
        while (!settled) {
          await sleep(1000);
          const fresh = await this.prisma.crawlJob.findUnique({
            where: { id: jobId }, select: { cancelRequested: true },
          });
          if (fresh?.cancelRequested) {
            await this.finish(job, 'cancelled',
              '已停止（环境补齐可能仍在后台进行，装好后下次抓取直接开始）');
            return;
          }
          if (Date.now() > deadline) {
            await this.finish(job, 'timeout',
              `环境补齐超过设定超时（${job.timeoutSeconds} 秒）：已终止。`
              + '浏览器可能仍在后台下载，装好后再抓；或调大超时、'
              + '或按直链手动下载浏览器后重试');
            return;
          }
        }
        await provPromise;
        if (!result?.all_ok) {
          await this.finish(job, 'error', '浏览器环境自动补齐失败，请到接口发现页查看补齐日志');
          return;
        }
        await this.stage(job, '浏览器环境已就绪');
      }
      const stamp = `${jobId}-${Date.now()}`;
      cfgPath = join(tmpdir(), `platform-crawl-${stamp}.json`);
      errPath = join(tmpdir(), `platform-crawl-${stamp}.log`);
      await fsp.writeFile(cfgPath, JSON.stringify(cfg), 'utf-8');
      errFd = openSync(errPath, 'w');
      proc = spawn(pythonBin(), [join(elementsPyDir(), 'crawl_runner.py'), cfgPath], {
        env: process.env, stdio: ['ignore', 'pipe', errFd],
      });
      this.registry.set(jobId, { proc });
      let spawnError: Error | null = null;
      const exitPromise = new Promise<number | null>((resolveExit) => {
        (proc as ChildProcess).once('exit', (code) => resolveExit(code));
        (proc as ChildProcess).once('error', (err) => {
          spawnError = err;
          resolveExit(null);
        });
      });
      const queue: string[] = [];
      let notify: (() => void) | null = null;
      let eof = false;
      const wake = () => { const n = notify; notify = null; n?.(); };
      const rl = createInterface({ input: proc.stdout as any });
      rl.on('line', (line) => { queue.push(line); wake(); });
      rl.on('close', () => { eof = true; wake(); });
      await this.stage(job, `浏览器已启动，开始抓取：${cfg.start_url}`);
      const state: RunState = { pendingShot: null, summary: {}, finalError: '' };
      let timedOut = false;
      let cancelled = false;
      while (true) {
        if (!queue.length) {
          if (eof) break;
          const got = await new Promise<boolean>((res) => {
            const timer = setTimeout(() => { notify = null; res(false); }, 500);
            notify = () => { clearTimeout(timer); res(true); };
          });
          if (!got) { // 0.5 秒 tick：检查取消与总超时
            const fresh = await this.prisma.crawlJob.findUnique({
              where: { id: jobId }, select: { cancelRequested: true },
            });
            if (fresh?.cancelRequested) {
              cancelled = true;
              proc.kill('SIGKILL');
              break;
            }
            if (Date.now() > deadline) {
              timedOut = true;
              proc.kill('SIGKILL');
              break;
            }
            continue;
          }
        }
        const raw = queue.shift();
        if (raw === undefined) continue;
        const line = raw.trim();
        if (!line) continue;
        let payload: any;
        try {
          payload = JSON.parse(line);
        } catch {
          continue;
        }
        await this.handlePayload(job, projectId, payload, state);
      }
      if (spawnError) {
        // 子进程根本没拉起来：对齐 Django Popen 抛错 -> 外层兜底的文案
        await this.finish(job, 'error',
          `抓取异常：${String((spawnError as Error).message ?? spawnError).slice(0, 200)}`);
        return;
      }
      let exitCode = await Promise.race([
        exitPromise, sleep(10000).then(() => null),
      ]);
      if (exitCode === null) {
        try { proc.kill('SIGKILL'); } catch { /* 已退出 */ }
        exitCode = -9;
      }
      if (errFd !== null) {
        try { closeSync(errFd); } catch { /* 已关闭 */ }
        errFd = null;
      }
      const fresh = await this.prisma.crawlJob.findUnique({
        where: { id: jobId }, select: { cancelRequested: true },
      });
      let extraError = '';
      if ((exitCode ?? 0) !== 0) {
        try {
          const tail = await fsp.readFile(errPath, 'utf-8');
          extraError = tail.slice(-300);
        } catch { /* 日志缺失时用兜底文案 */ }
        extraError = extraError || '未知错误';
      }
      await this.finishFromOutcome(job, state, {
        cancelled: cancelled || Boolean(fresh?.cancelRequested),
        timedOut, extraError,
      });
    } catch (exc) { // 编排层兜底：任务不能永远停在 running
      await this.finishErrorIfRunning(jobId, exc);
      if (proc) {
        try { proc.kill('SIGKILL'); } catch { /* 已退出 */ }
      }
    } finally {
      this.registry.delete(jobId);
      if (errFd !== null) {
        try { closeSync(errFd); } catch { /* 已关闭 */ }
      }
      for (const p of [cfgPath, errPath]) {
        if (p) {
          try { await fsp.unlink(p); } catch { /* 已清理 */ }
        }
      }
    }
  }

  // ---------- 执行体二：runner 的 TS 爬虫（对齐 _run_job_ts） ----------

  private async runJobTs(jobId: number, cfg: Record<string, any>): Promise<void> {
    try {
      const job = await this.loadLocal(jobId);
      const projectId = job.projectId;
      await this.stage(job, '经 TS 爬虫服务抓取（迁移第二步：爬虫已移植 TypeScript）');
      const crawlId = await tsCrawl.start(cfg);
      if (!crawlId) {
        await this.finish(job, 'error', 'TS 爬虫服务启动抓取失败，请确认 runner 正在运行');
        return;
      }
      this.registry.set(jobId, { crawlId });
      const deadline = Date.now() + job.timeoutSeconds * 1000;
      const state: RunState = { pendingShot: null, summary: {}, finalError: '' };
      let offset = 0;
      let outcome = '';
      while (true) {
        const snap = await tsCrawl.snapshot(crawlId);
        if (snap === null) {
          state.finalError = state.finalError || 'TS 爬虫服务连接中断';
          break;
        }
        const events = Array.isArray(snap.events) ? snap.events : [];
        for (const payload of events.slice(offset)) {
          if (payload && typeof payload === 'object') {
            await this.handlePayload(job, projectId, payload, state);
          }
        }
        offset = events.length;
        const fresh = await this.prisma.crawlJob.findUnique({
          where: { id: jobId }, select: { cancelRequested: true },
        });
        if (fresh?.cancelRequested) job.cancelRequested = true;
        if (job.cancelRequested) {
          await tsCrawl.cancel(crawlId);
          outcome = 'cancelled';
          break;
        }
        if (Date.now() > deadline) {
          await tsCrawl.cancel(crawlId);
          outcome = 'timeout';
          break;
        }
        const status = snap.status;
        if (status === 'done' || status === 'error' || status === 'cancelled') {
          if (status === 'cancelled') outcome = 'cancelled';
          else if (status === 'error' && !state.finalError) {
            state.finalError = String(snap.error || 'TS 爬虫进程异常退出');
          }
          break;
        }
        await sleep(1000);
      }
      const fresh = await this.prisma.crawlJob.findUnique({
        where: { id: jobId }, select: { cancelRequested: true },
      });
      await this.finishFromOutcome(job, state, {
        cancelled: outcome === 'cancelled' || Boolean(fresh?.cancelRequested),
        timedOut: outcome === 'timeout',
      });
    } catch (exc) { // 编排层兜底：任务不能永远停在 running
      await this.finishErrorIfRunning(jobId, exc);
    } finally {
      this.registry.delete(jobId);
    }
  }
}
