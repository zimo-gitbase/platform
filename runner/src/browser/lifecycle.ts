/**
 * 统一真实 Chromium 测试浏览器生命周期管理器
 *
 * 唯一入口：runner 内所有自动化执行（Playwright Test、爬虫、CDP 探针、浏览器代理、验收套件）
 * 均通过本模块启动、隔离与回收真实 Chromium（Google Chrome for Testing）。
 *
 * 锁定不变量：
 * 1. 真实内核：强制使用 Playwright 精确版本绑定的完整 Chromium 二进制，严禁降级为假浏览器或快照模拟；
 * 2. 无痕化账号：显式禁用 Chrome Sync / 首次运行向导 / 账号拦截，默认独立临时目录与干净 Context；
 * 3. 进程与目录零残留：注册信号与异常回收钩子，追踪 OS PID + 会话标识参数，任何退出路径强制清理；
 * 4. 环境自适应：CI 自动无头，本地支持有头调试（TEST_HEADED=1 / HEADLESS=0），断言行为一致。
 */
import * as crypto from 'crypto';
import * as fs from 'fs';
import * as os from 'os';
import * as path from 'path';
import { execFileSync } from 'child_process';
import {
  chromium,
  type Browser,
  type BrowserContext,
  type BrowserContextOptions,
  type LaunchOptions,
  type Page,
  type Route,
} from '@playwright/test';

export const SESSION_FLAG_PREFIX = '--platform-browser-session=';

/** 剥离 Chrome 账号同步与干扰弹窗，保持渲染引擎/V8/默认 Web 行为与真实 Chrome 完全一致。 */
export const CLEAN_CHROME_ARGS: readonly string[] = [
  '--disable-sync',
  '--no-first-run',
  '--no-default-browser-check',
  '--disable-background-networking',
  '--disable-component-update',
  '--disable-domain-reliability',
  '--disable-features=Sync,ChromeWhatsNewUI,SigninIntercept,OptimizationHints,Translate',
  '--password-store=basic',
  '--use-mock-keychain',
  '--metrics-recording-only',
];

export interface BrowserLaunchRequest {
  /** 显式覆盖有头/无头；未传时自动按环境判定（CI 强制无头，本地可由 TEST_HEADED=1 切有头）。 */
  headless?: boolean;
  /** 可选额外启动参数。 */
  extraArgs?: string[];
  /** 显式指定会话标识（主要用于崩溃反证与进程审计）。 */
  sessionId?: string;
  /** 慢动作毫秒数（仅本地调试使用，默认为 0）。 */
  slowMo?: number;
}

export interface RouteMockRule {
  url: string | RegExp | ((url: URL) => boolean);
  handler: (route: Route) => Promise<void> | void;
}

export interface ContextCreateOptions extends Omit<BrowserContextOptions, 'recordVideo'> {
  /** 可选登录态复用文件（storageState JSON 路径）。 */
  storageStatePath?: string;
  /** 可选网络打桩规则；不传即直连真实站点。 */
  routeMocks?: RouteMockRule[];
  /** 启用 Playwright Trace 录制（用于失败追溯）。 */
  trace?: boolean;
  /** 产物落盘目录（开启 trace / video 时写入此目录）。 */
  artifactsDir?: string;
  /** 是否开启录屏（失败保留）；也可传自定义 Playwright recordVideo 配置。 */
  recordVideo?: boolean | BrowserContextOptions['recordVideo'];
}

export interface FailureArtifacts {
  tracePath?: string;
  screenshotPath?: string;
  videoPath?: string;
}

export interface ResolvedChromiumInfo {
  executablePath: string;
  source: 'env:PW_CHROMIUM_PATH' | 'playwright-bundled';
  playwrightVersion: string;
}

const RUNNER_ROOT = path.resolve(__dirname, '..', '..');

export function getPinnedPlaywrightVersion(): string {
  try {
    const pkg = JSON.parse(
      fs.readFileSync(path.join(RUNNER_ROOT, 'node_modules', '@playwright', 'test', 'package.json'), 'utf8'),
    );
    return String(pkg.version || 'unknown');
  } catch {
    return 'unknown';
  }
}

/**
 * 校验并返回完整 Chromium 二进制路径。
 * 严禁静默降级到不完整内核或假浏览器；缺失时直接给出明确安装命令。
 */
export function resolveChromiumExecutable(): ResolvedChromiumInfo {
  const playwrightVersion = getPinnedPlaywrightVersion();
  const envPath = (process.env.PW_CHROMIUM_PATH || '').trim();
  if (envPath) {
    if (!fs.existsSync(envPath)) {
      throw new Error(
        `PW_CHROMIUM_PATH 指向的浏览器不存在：${envPath}。请确认路径有效或取消该环境变量并使用 cd runner && npx playwright install chromium 安装。`,
      );
    }
    return { executablePath: envPath, source: 'env:PW_CHROMIUM_PATH', playwrightVersion };
  }

  const bundled = chromium.executablePath();
  if (!bundled || !fs.existsSync(bundled)) {
    throw new Error(
      `未找到 Playwright ${playwrightVersion} 绑定的完整 Chromium 二进制（期望路径：${bundled || 'unknown'}）。\n` +
        `请执行：cd runner && npx playwright install chromium`,
    );
  }
  return { executablePath: bundled, source: 'playwright-bundled', playwrightVersion };
}

/**
 * 环境自适应无头判定：
 * - CI 环境（CI=1/true）强制无头；
 * - 本地可通过 TEST_HEADED=1 / HEADED=1 / HEADLESS=0 切到有头模式调试；
 * - 未指定时默认无头，保证后台/无桌面环境与 CI 行为一致。
 */
export function resolveHeadlessMode(explicit?: boolean): boolean {
  const isCI = ['1', 'true', 'yes'].includes(String(process.env.CI || '').trim().toLowerCase());
  if (isCI) return true;
  if (typeof explicit === 'boolean') return explicit;
  const headedEnv = String(process.env.TEST_HEADED || process.env.HEADED || '').trim().toLowerCase();
  if (['1', 'true', 'yes'].includes(headedEnv)) return false;
  const headlessEnv = String(process.env.HEADLESS || '').trim().toLowerCase();
  if (['0', 'false', 'no'].includes(headlessEnv)) return false;
  if (['1', 'true', 'yes'].includes(headlessEnv)) return true;
  return true;
}

/** 根据浏览器启动参数组装完整 LaunchOptions，确保真实 Chromium 内核与无账号同步。 */
export function buildChromiumLaunchOptions(req: BrowserLaunchRequest = {}): {
  launchOptions: LaunchOptions;
  sessionId: string;
  sessionDir: string;
  resolved: ResolvedChromiumInfo;
  headless: boolean;
} {
  const resolved = resolveChromiumExecutable();
  const headless = resolveHeadlessMode(req.headless);
  const sessionId = req.sessionId || `${process.pid}-${Date.now().toString(36)}-${crypto.randomBytes(4).toString('hex')}`;
  const sessionDir = path.join(os.tmpdir(), `platform-chromium-${sessionId}`);
  fs.mkdirSync(path.join(sessionDir, 'cache'), { recursive: true });
  fs.mkdirSync(path.join(sessionDir, 'downloads'), { recursive: true });

  const args: string[] = [
    ...CLEAN_CHROME_ARGS,
    `${SESSION_FLAG_PREFIX}${sessionId}`,
    `--disk-cache-dir=${path.join(sessionDir, 'cache')}`,
  ];
  if (headless) {
    // 强制完整 Chromium 的新版无头管线，渲染引擎/V8/功能集与真实有头 Chrome 一致
    args.push('--headless=new');
  }
  if (process.platform === 'linux' && process.env.CI) {
    args.push('--no-sandbox', '--disable-dev-shm-usage');
  }
  if (req.extraArgs?.length) {
    args.push(...req.extraArgs);
  }

  const launchOptions: LaunchOptions = {
    executablePath: resolved.executablePath,
    headless,
    args,
    downloadsPath: path.join(sessionDir, 'downloads'),
    slowMo: req.slowMo,
    // 信号由 TestBrowserManager 统一接管，确保先完整回收再退出
    handleSIGINT: false,
    handleSIGTERM: false,
    handleSIGHUP: false,
  };
  return { launchOptions, sessionId, sessionDir, resolved, headless };
}

/** 扫描 OS 进程表中带有指定 sessionId（或任意平台会话标记）的 Chromium PID。 */
export function findChromiumPidsBySession(sessionId: string): number[] {
  if (!sessionId) return [];
  const marker = `${SESSION_FLAG_PREFIX}${sessionId}`;
  try {
    const out = execFileSync('ps', ['-axo', 'pid=,args='], { encoding: 'utf8', stdio: ['ignore', 'pipe', 'ignore'] });
    const pids: number[] = [];
    for (const line of out.split('\n')) {
      const trimmed = line.trim();
      if (!trimmed || !trimmed.includes(marker)) continue;
      const match = trimmed.match(/^(\d+)\s+/);
      if (match) {
        const pid = Number(match[1]);
        if (pid > 0 && pid !== process.pid) pids.push(pid);
      }
    }
    return pids;
  } catch {
    return [];
  }
}

function sleepSyncMs(ms: number): void {
  try {
    Atomics.wait(new Int32Array(new SharedArrayBuffer(4)), 0, 0, ms);
  } catch {
    const end = Date.now() + ms;
    while (Date.now() < end) {
      /* fallback */
    }
  }
}

/** 强制清理指定 sessionId 的所有残留 Chromium 进程及其子进程，并短等待 OS 完成进程退出。 */
export function forceKillSessionProcesses(sessionId: string, rootPid?: number | null): void {
  const deadline = Date.now() + 1500;
  let first = true;
  while (Date.now() < deadline) {
    const targets = new Set<number>(findChromiumPidsBySession(sessionId));
    if (first && rootPid && rootPid > 0 && rootPid !== process.pid) {
      targets.add(rootPid);
    }
    first = false;
    if (targets.size === 0) break;
    for (const pid of targets) {
      try {
        process.kill(pid, 'SIGKILL');
      } catch {
        /* 进程已退出 */
      }
    }
    sleepSyncMs(25);
  }
}

function safeRemoveDir(dir: string): void {
  const deadline = Date.now() + 1000;
  while (Date.now() < deadline) {
    try {
      fs.rmSync(dir, { recursive: true, force: true, maxRetries: 5, retryDelay: 25 });
    } catch {
      /* 等待 OS 释放被杀进程的最后文件句柄 */
    }
    if (!fs.existsSync(dir)) return;
    sleepSyncMs(25);
  }
}

export class ManagedContext {
  readonly context: BrowserContext;
  private readonly traceEnabled: boolean;
  private readonly artifactsDir: string;
  private closed = false;

  constructor(context: BrowserContext, traceEnabled: boolean, artifactsDir: string) {
    this.context = context;
    this.traceEnabled = traceEnabled;
    this.artifactsDir = artifactsDir;
  }

  async newPage(): Promise<Page> {
    return this.context.newPage();
  }

  async saveStorageState(filePath: string): Promise<string> {
    fs.mkdirSync(path.dirname(filePath), { recursive: true });
    await this.context.storageState({ path: filePath });
    return filePath;
  }

  /**
   * 结束 Context；当 failed=true 时自动落盘 Trace、所有打开页面的失败截图与视频路径。
   */
  async close(options: { failed?: boolean; label?: string } = {}): Promise<FailureArtifacts> {
    if (this.closed) return {};
    this.closed = true;
    const artifacts: FailureArtifacts = {};
    const slug = (options.label || 'case').replace(/[^a-zA-Z0-9._-]+/g, '_').slice(0, 60);
    const outDir = path.join(this.artifactsDir, `${slug}-${Date.now().toString(36)}`);

    try {
      if (options.failed) {
        fs.mkdirSync(outDir, { recursive: true });
        const pages = this.context.pages();
        if (pages.length > 0 && !pages[0].isClosed()) {
          const shot = path.join(outDir, 'failure.png');
          try {
            await pages[0].screenshot({ path: shot, fullPage: true });
            artifacts.screenshotPath = shot;
          } catch {
            /* 页面崩溃时允许跳过截图，继续保留 trace/video */
          }
        }
        if (this.traceEnabled) {
          const tracePath = path.join(outDir, 'trace.zip');
          try {
            await this.context.tracing.stop({ path: tracePath });
            artifacts.tracePath = tracePath;
          } catch {
            /* tracing 未启动时忽略 */
          }
        }
      } else if (this.traceEnabled) {
        try {
          await this.context.tracing.stop();
        } catch {
          /* 忽略 */
        }
      }

      const pagesBeforeClose = this.context.pages();
      const videoHandle = pagesBeforeClose[0]?.video() || null;
      await this.context.close();

      if (videoHandle) {
        try {
          const rawVideo = await videoHandle.path();
          if (options.failed && rawVideo && fs.existsSync(rawVideo)) {
            fs.mkdirSync(outDir, { recursive: true });
            const dest = path.join(outDir, 'failure.webm');
            fs.copyFileSync(rawVideo, dest);
            artifacts.videoPath = dest;
          }
          if (rawVideo && fs.existsSync(rawVideo)) {
            fs.rmSync(rawVideo, { force: true });
          }
        } catch {
          /* 忽略视频清理失败 */
        }
      }
    } catch {
      try {
        await this.context.close();
      } catch {
        /* 已关闭 */
      }
    }
    return artifacts;
  }
}

export class ManagedBrowser {
  readonly browser: Browser;
  readonly sessionId: string;
  readonly sessionDir: string;
  readonly executablePath: string;
  readonly headless: boolean;
  readonly version: string;
  readonly pid: number | null;
  private readonly contexts = new Set<ManagedContext>();
  private closed = false;
  private readonly onDispose: () => void;

  constructor(params: {
    browser: Browser;
    sessionId: string;
    sessionDir: string;
    executablePath: string;
    headless: boolean;
    onDispose: () => void;
  }) {
    this.browser = params.browser;
    this.sessionId = params.sessionId;
    this.sessionDir = params.sessionDir;
    this.executablePath = params.executablePath;
    this.headless = params.headless;
    this.version = params.browser.version();
    // Playwright Browser 实现暴露 process()；若不存在则通过会话标记回查 PID
    const proc = (params.browser as unknown as { process?: () => { pid?: number } | null }).process?.();
    this.pid = proc?.pid ?? findChromiumPidsBySession(params.sessionId)[0] ?? null;
    this.onDispose = params.onDispose;
  }

  /**
   * 派发一个完全隔离的干净 BrowserContext（独立 cookie/storage/cache），
   * 自动修正 UA 消除 HeadlessChrome 差异，可选加载 storageState 与网络打桩规则。
   */
  async newContext(opts: ContextCreateOptions = {}): Promise<ManagedContext> {
    if (this.closed) {
      throw new Error('ManagedBrowser 已关闭，不能再创建 BrowserContext');
    }
    const {
      storageStatePath,
      routeMocks,
      trace = false,
      artifactsDir = path.join(this.sessionDir, 'artifacts'),
      recordVideo = false,
      ...pwOpts
    } = opts;

    const ua = pwOpts.userAgent || this.standardChromeUserAgent();
    const contextOpts: BrowserContextOptions = {
      viewport: { width: 1280, height: 800 },
      ...pwOpts,
      userAgent: ua,
    };
    if (storageStatePath) {
      if (!fs.existsSync(storageStatePath)) {
        throw new Error(`指定的 storageState 文件不存在：${storageStatePath}`);
      }
      contextOpts.storageState = storageStatePath;
    }
    if (recordVideo) {
      const videoDir = path.join(this.sessionDir, 'videos');
      fs.mkdirSync(videoDir, { recursive: true });
      contextOpts.recordVideo =
        typeof recordVideo === 'object' ? recordVideo : { dir: videoDir, size: { width: 1280, height: 800 } };
    }

    const context = await this.browser.newContext(contextOpts);
    if (trace) {
      await context.tracing.start({ screenshots: true, snapshots: true, sources: true });
    }
    if (routeMocks?.length) {
      for (const rule of routeMocks) {
        await context.route(rule.url, rule.handler);
      }
    }

    const managed = new ManagedContext(context, trace, artifactsDir);
    this.contexts.add(managed);
    const origClose = managed.close.bind(managed);
    managed.close = async (closeOpts) => {
      try {
        return await origClose(closeOpts);
      } finally {
        this.contexts.delete(managed);
      }
    };
    return managed;
  }

  private standardChromeUserAgent(): string {
    const platformToken =
      process.platform === 'darwin'
        ? 'Macintosh; Intel Mac OS X 10_15_7'
        : process.platform === 'win32'
          ? 'Windows NT 10.0; Win64; x64'
          : 'X11; Linux x86_64';
    return `Mozilla/5.0 (${platformToken}) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/${this.version} Safari/537.36`;
  }

  /** 优雅关闭所有 Context 与 Browser，并兜底强制回收进程与临时目录。 */
  async close(): Promise<void> {
    if (this.closed) return;
    this.closed = true;
    try {
      for (const ctx of Array.from(this.contexts)) {
        await ctx.close().catch(() => undefined);
      }
      this.contexts.clear();
      await Promise.race([
        this.browser.close().catch(() => undefined),
        new Promise<void>((resolve) => setTimeout(resolve, 4000)),
      ]);
    } finally {
      forceKillSessionProcesses(this.sessionId, this.pid);
      safeRemoveDir(this.sessionDir);
      this.onDispose();
    }
  }

  /** 同步硬回收（仅在 process.on('exit') 或致命异常时触发）。 */
  forceDisposeSync(): void {
    this.closed = true;
    forceKillSessionProcesses(this.sessionId, this.pid);
    safeRemoveDir(this.sessionDir);
    this.onDispose();
  }
}

class TestBrowserManagerImpl {
  private readonly active = new Set<ManagedBrowser>();
  private hooksInstalled = false;

  private ensureProcessHooks(): void {
    if (this.hooksInstalled) return;
    this.hooksInstalled = true;

    const cleanupSync = () => {
      for (const handle of Array.from(this.active)) {
        handle.forceDisposeSync();
      }
    };

    const handleSignal = (sig: NodeJS.Signals) => {
      cleanupSync();
      // 恢复默认语义并以标准信号退出码退出
      process.exit(sig === 'SIGINT' ? 130 : sig === 'SIGTERM' ? 143 : 129);
    };

    process.on('exit', cleanupSync);
    process.once('SIGINT', () => handleSignal('SIGINT'));
    process.once('SIGTERM', () => handleSignal('SIGTERM'));
    process.once('SIGHUP', () => handleSignal('SIGHUP'));
    process.on('uncaughtException', (err) => {
      cleanupSync();
      // 打印原始异常后以非零码退出，绝不静默吞错
      console.error(err);
      process.exit(1);
    });
    process.on('unhandledRejection', (reason) => {
      cleanupSync();
      console.error(reason);
      process.exit(1);
    });
  }

  async launch(req: BrowserLaunchRequest = {}): Promise<ManagedBrowser> {
    this.ensureProcessHooks();
    const { launchOptions, sessionId, sessionDir, resolved, headless } = buildChromiumLaunchOptions(req);
    let browser: Browser;
    try {
      browser = await chromium.launch(launchOptions);
    } catch (err) {
      forceKillSessionProcesses(sessionId);
      safeRemoveDir(sessionDir);
      throw err;
    }

    const managed = new ManagedBrowser({
      browser,
      sessionId,
      sessionDir,
      executablePath: resolved.executablePath,
      headless,
      onDispose: () => {
        this.active.delete(managed);
      },
    });
    this.active.add(managed);
    return managed;
  }

  /** 一次性包装：自动启动浏览器与干净 Context，执行完（无论成功/失败）保证回收。 */
  async withPage<T>(
    fn: (ctx: { page: Page; context: ManagedContext; browser: ManagedBrowser }) => Promise<T>,
    options: { launch?: BrowserLaunchRequest; context?: ContextCreateOptions; label?: string } = {},
  ): Promise<T> {
    const browser = await this.launch(options.launch);
    let managedCtx: ManagedContext | null = null;
    let failed = false;
    try {
      managedCtx = await browser.newContext(options.context);
      const page = await managedCtx.newPage();
      return await fn({ page, context: managedCtx, browser });
    } catch (err) {
      failed = true;
      throw err;
    } finally {
      if (managedCtx) {
        await managedCtx.close({ failed, label: options.label }).catch(() => undefined);
      }
      await browser.close().catch(() => undefined);
    }
  }

  async disposeAll(): Promise<void> {
    const list = Array.from(this.active);
    await Promise.all(list.map((b) => b.close().catch(() => undefined)));
  }

  activeCount(): number {
    return this.active.size;
  }
}

export const browserManager = new TestBrowserManagerImpl();

/**
 * 为 @playwright/test 配置文件生成统一的真实 Chromium launchOptions（供 server.ts 与测试配置共用）。
 */
export function getPlaywrightChromiumUseOptions(explicitHeadless?: boolean): {
  browserName: 'chromium';
  headless: boolean;
  launchOptions: LaunchOptions;
  viewport: { width: number; height: number };
} {
  const resolved = resolveChromiumExecutable();
  const headless = resolveHeadlessMode(explicitHeadless);
  const args = [...CLEAN_CHROME_ARGS];
  if (headless) {
    args.push('--headless=new');
  }
  if (process.platform === 'linux' && process.env.CI) {
    args.push('--no-sandbox', '--disable-dev-shm-usage');
  }
  return {
    browserName: 'chromium',
    headless,
    viewport: { width: 1280, height: 800 },
    launchOptions: {
      executablePath: resolved.executablePath,
      args,
    },
  };
}
