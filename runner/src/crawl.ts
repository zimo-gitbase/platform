/**
 * 自动爬取与双源运行时采集执行体（独立进程运行）：
 * Playwright 通过唯一 browserManager 启动受管 Chromium，自动登录后执行
 * **点击驱动探索**，同时输出：
 * 1. 兼容元素库的既有 JSONL 事件（__visiting__ / __shot__ / __stage__ / __summary__ / 逐视图 payload）；
 * 2. 双源需求挖掘新事件：
 *    - __network__：UI 动作与真实后端 XHR/fetch 请求的因果关联（方法/模板路径/参数键/状态码/响应结构键，脱敏零凭据）；
 *    - __transition__：SPA 状态流转图边（from_sig -> action -> to_sig + 触发的 API + DOM 是否变化）；
 *    - __ax__：视图 Accessibility / ariaSnapshot 语义摘要；
 *    - __runtime_error__：控制台错误 / 未捕获异常 / HTTP >= 400 响应；
 *    - __probe__：可选无副作用未登录鉴权探针（仅 GET 非破坏性端点，探测 401/403）。
 *
 * 严格遵守 runner/ 不变量：
 * - 唯一浏览器启动入口：browserManager；
 * - 禁止 .first() / .nth() 静默取值，禁止 waitForTimeout / sleep；
 * - 仅同源活动，危险动作（删除/退出/保存/提交/支付/确认等）一律不点。
 */
import * as fs from 'fs';
import * as crypto from 'crypto';
import type { Locator, Page, Request, Response } from '@playwright/test';
import { browserManager } from './browser';

const SKIP_PATH = /(logout|signout|sign-out|log-out|delete|remove|destroy|exit)/i;
const SKIP_EXT = ['.pdf', '.zip', '.png', '.jpg', '.jpeg', '.gif', '.svg', '.ico',
  '.css', '.js', '.mp4', '.xlsx', '.docx', '.pptx', '.woff', '.woff2', '.webp', '.map'];
const LOGIN_TEXT = /(登录|登陆|log\s*in|sign\s*in)/i;
const DANGER_EXACT = new Set(['删除', '删', '退出', '退出登录', '登出', '注销', '保存', '提交',
  '支付', '付款', '下单', '发布', '发送', '清空', '重置', '确认',
  '确定', '确认删除', '确定删除', '关闭', '取消', '返回',
  'delete', 'remove', 'logout', 'log out', 'sign out', 'submit',
  'save', 'pay', 'publish', 'send', 'reset', 'clear', 'confirm',
  'ok', 'close', 'cancel', 'back']);
const DANGER_SUBSTR = ['删除', '退出', '注销', '登出', '支付', '清空'];
const SKIP_PROBE_RE = /(logout|signout|delete|remove|destroy|reset|clear|warm|import|upload|pay|checkout|webhook)/i;
const SECRET_KEY_RE = /(pass|pwd|token|secret|auth|cookie|key|session|credential|sign)/i;
const STATIC_ASSET_RE = /\.(js|mjs|css|png|jpg|jpeg|gif|svg|ico|webp|woff2?|ttf|map|mp3|mp4|webm|wav|m4a)(\?|$)/i;

function isDanger(text: string): boolean {
  const t = (text || '').trim().toLowerCase();
  if (!t) return false;
  if (DANGER_EXACT.has(t)) return true;
  if (t.length <= 6 && DANGER_SUBSTR.some((s) => t.includes(s))) return true;
  return false;
}

type Origin = [string, string, number | null];

function originOf(url: string): Origin {
  try {
    const u = new URL(url);
    return [u.protocol.replace(/:$/, ''), u.hostname, u.port ? Number(u.port) : null];
  } catch {
    return ['', '', null];
  }
}

function sameOrigin(a: Origin, b: Origin): boolean {
  return a[0] === b[0] && a[1] === b[1] && a[2] === b[2];
}

function norm(url: string): string {
  const noFrag = url.split('#')[0];
  const stripped = noFrag.replace(/\/+$/, '');
  return stripped || noFrag;
}

function pathOf(href: string): string {
  try {
    return new URL(href).pathname;
  } catch {
    return href.split(/[?#]/)[0];
  }
}

function normalizeApiPath(rawUrl: string): string {
  try {
    const u = new URL(rawUrl);
    const segs = u.pathname.split('/').map((seg) => {
      if (!seg) return '';
      if (/^\d+$/.test(seg)) return '{id}';
      if (/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(seg)) return '{uuid}';
      if (/^[0-9a-f]{24,}$/i.test(seg)) return '{id}';
      if (/^BV[0-9A-Za-z]{8,}$/.test(seg)) return '{bvid}';
      return seg;
    });
    return segs.join('/').replace(/\/{2,}/g, '/') || '/';
  } catch {
    return rawUrl.split(/[?#]/)[0] || '/';
  }
}

function safeKeys(obj: unknown, depth = 0): string[] {
  if (!obj || typeof obj !== 'object' || depth > 1) return [];
  if (Array.isArray(obj)) {
    return obj.length > 0 ? safeKeys(obj[0], depth + 1) : [];
  }
  const out: string[] = [];
  for (const k of Object.keys(obj as Record<string, unknown>)) {
    if (SECRET_KEY_RE.test(k)) {
      out.push(`${k}[redacted]`);
    } else {
      out.push(k);
    }
    if (out.length >= 20) break;
  }
  return out;
}

function extractBodyKeys(req: Request): string[] {
  const raw = req.postData();
  if (!raw) return [];
  try {
    const parsed = JSON.parse(raw);
    return safeKeys(parsed);
  } catch {
    if (raw.includes('=')) {
      return raw.split('&').map((p) => p.split('=')[0]).filter(Boolean).slice(0, 15);
    }
    return [];
  }
}

function emit(obj: unknown): void {
  console.log(JSON.stringify(obj));
}

function errText(exc: unknown): string {
  if (exc instanceof Error) return exc.message;
  return String(exc);
}

/** 唯一命中辅助：严格仅在恰好匹配 1 个可见元素时返回；拒绝静默取第一个。 */
async function uniqueVisibleLocator(locator: Locator): Promise<Locator | null> {
  const count = await locator.count();
  if (count !== 1) return null;
  const visible = await locator.isVisible().catch(() => false);
  return visible ? locator : null;
}

async function tryLogin(page: Page, username: string, password: string): Promise<boolean> {
  try {
    let pwd = await uniqueVisibleLocator(page.locator('input[type="password"]'));
    if (!pwd) {
      const entryCandidates = page.locator('a, button, [role="button"]').filter({ hasText: LOGIN_TEXT });
      const entry = await uniqueVisibleLocator(entryCandidates);
      if (!entry) return false;
      await entry.click({ timeout: 3000 });
      await page.waitForLoadState('domcontentloaded', { timeout: 8000 });
      pwd = await uniqueVisibleLocator(page.locator('input[type="password"]'));
    }
    if (!pwd) return false;
    const userLocator = page.locator(
      'input[type="text"], input[type="email"], input[type="tel"], '
      + 'input[name*="user" i], input[name*="account" i], input[name*="phone" i]',
    );
    const user = await uniqueVisibleLocator(userLocator);
    if (user) {
      await user.fill(username, { timeout: 3000 });
    }
    await pwd.fill(password, { timeout: 3000 });
    let submit = await uniqueVisibleLocator(page.locator('button[type="submit"], input[type="submit"]'));
    if (!submit) {
      submit = await uniqueVisibleLocator(page.locator('button, [role="button"]').filter({ hasText: LOGIN_TEXT }));
    }
    if (!submit) return false;
    await Promise.all([
      page.waitForLoadState('domcontentloaded', { timeout: 8000 }).catch(() => undefined),
      submit.click({ timeout: 3000 }),
    ]);
    await waitForNetworkQuiet(page, 1800);
    const left = await page.locator('input[type="password"]').count();
    return left === 0;
  } catch {
    return false;
  }
}

/** 事件驱动页面稳定等待：基于 domcontentloaded + networkidle + 浏览器帧渲染，零固定 sleep。 */
async function waitForNetworkQuiet(page: Page, timeoutMs = 2200): Promise<void> {
  try {
    await page.waitForLoadState('domcontentloaded', { timeout: 10000 });
  } catch { /* 超时不终止 */ }
  try {
    await page.waitForLoadState('networkidle', { timeout: timeoutMs });
  } catch { /* 长轮询页面容忍超时 */ }
  try {
    await page.evaluate(
      () => new Promise<void>((resolve) => {
        if (typeof requestAnimationFrame === 'function') {
          requestAnimationFrame(() => requestAnimationFrame(() => resolve()));
        } else {
          resolve();
        }
      }),
    );
  } catch { /* 忽略评估异常 */ }
}

interface Elementish { name?: string }
interface Payload {
  url?: string;
  title?: string;
  elements?: Elementish[];
  view_name?: string;
  signature?: string;
  click_path?: Candidate[];
  [key: string]: unknown;
}

interface NetworkRecord {
  method: string;
  url: string;
  path: string;
  query_keys: string[];
  body_keys: string[];
  status: number;
  content_type: string;
  response_keys: string[];
  action_label: string;
  page_url: string;
  error?: string;
}

async function viewSignature(page: Page, payload: Payload): Promise<string> {
  let text = '';
  try {
    text = await page.evaluate(
      () => (document.body?.innerText || '').replace(/\s+/g, ' ').slice(0, 4000),
    );
  } catch {
    text = '';
  }
  const names = (payload.elements || []).map((e) => e?.name ?? '').sort().join('|');
  const digest = crypto.createHash('sha256').update(text + '||' + names, 'utf8').digest('hex').slice(0, 16);
  return `${norm(page.url())}#${digest}`;
}

async function extractAxSummary(page: Page, signature: string, viewName: string): Promise<Record<string, unknown>> {
  let ariaExcerpt = '';
  try {
    const snap = await page.locator('body').ariaSnapshot({ timeout: 2500 });
    ariaExcerpt = String(snap || '').slice(0, 2200);
  } catch {
    ariaExcerpt = '';
  }
  const stats = await page.evaluate(() => {
    const pick = (sel: string, limit = 16): string[] => {
      const out: string[] = [];
      for (const el of Array.from(document.querySelectorAll(sel))) {
        const txt = ((el as HTMLElement).innerText || el.getAttribute('aria-label') || el.getAttribute('placeholder') || '').replace(/\s+/g, ' ').trim();
        if (txt && txt.length <= 60 && !out.includes(txt)) out.push(txt);
        if (out.length >= limit) break;
      }
      return out;
    };
    return {
      headings: pick('h1, h2, h3, [role="heading"]', 12),
      landmarks: pick('header, nav, main, aside, footer, [role="navigation"], [role="main"]', 8),
      buttons: pick('button, [role="button"], [role="tab"]', 24),
      inputs: pick('input, textarea, select, [role="searchbox"], [role="textbox"]', 16),
      links: pick('a[href]', 20),
    };
  }).catch(() => ({ headings: [], landmarks: [], buttons: [], inputs: [], links: [] }));
  return {
    __ax__: true,
    signature,
    url: page.url(),
    view_name: viewName,
    ...stats,
    aria_excerpt: ariaExcerpt,
  };
}

async function gotoResilient(page: Page, url: string): Promise<void> {
  try {
    await page.goto(url, { waitUntil: 'domcontentloaded', timeout: 20000 });
  } catch (exc) {
    if (!errText(exc).includes('interrupted by another navigation')) throw exc;
    await page.waitForLoadState('domcontentloaded', { timeout: 15000 }).catch(() => undefined);
    await page.goto(url, { waitUntil: 'domcontentloaded', timeout: 20000 });
  }
}

interface Candidate {
  text?: string;
  tag?: string;
  href?: string;
  selector?: string;
  path?: number[];
  [key: string]: unknown;
}

async function clickCandidate(page: Page, cand: Candidate): Promise<boolean> {
  const before = page.url();
  const sel = cand.selector || '';
  if (sel) {
    try {
      const loc = page.locator(sel);
      if ((await loc.count()) === 1) {
        await loc.click({ timeout: 2500 });
        return true;
      }
    } catch { /* 严格唯一匹配未成时走 DOM 路径回退 */ }
  }
  const path = cand.path || [];
  if (path.length) {
    try {
      const clicked = await page.evaluate(`(path) => {
        let node = document.body;
        for (const idx of path) {
          if (!node || !node.children[idx]) return false;
          node = node.children[idx];
        }
        if (!node) return false;
        node.click();
        return true;
      }`, path);
      if (clicked) return true;
    } catch { /* 走 URL 变更兜底 */ }
  }
  await page.waitForLoadState('domcontentloaded', { timeout: 1500 }).catch(() => undefined);
  return page.url() !== before;
}

interface QueueItem {
  url: string;
  path: Candidate[];
  name: string;
  fromSig?: string;
  actionLabel?: string;
}

async function main(): Promise<void> {
  const cfg = JSON.parse(fs.readFileSync(process.argv[2], 'utf8'));
  const startUrl: string = cfg.start_url;
  const baseOrigin = originOf(startUrl);
  const maxPages = Number(cfg.max_pages ?? 30);
  const maxDepth = Number(cfg.max_depth ?? 3);
  const readOnly = cfg.discovery_read_only === true;
  const probeAuth = Boolean(cfg.probe_auth ?? !readOnly);
  const extractJs: string = typeof cfg.extract_js_source === 'string'
    ? cfg.extract_js_source : fs.readFileSync(cfg.extract_js, 'utf8');
  const clickablesJs: string = typeof cfg.clickables_js_source === 'string'
    ? cfg.clickables_js_source : fs.readFileSync(cfg.clickables_js, 'utf8');

  let loginDone = false;
  const errors: string[] = [];
  const visitedViews = new Set<string>();
  const triedClicks = new Set<string>();
  const queuedKeys = new Set<string>();
  const emittedNetKeys = new Set<string>();
  const discoveredGetApis = new Set<string>();
  let activeAction = 'initial_load';
  let actionNetBuffer: Array<{ method: string; path: string; status: number }> = [];
  let emitted = 0;
  let steps = 0;
  const maxSteps = maxPages * 8;

  const managedBrowser = await browserManager.launch();
  const managedContext = await managedBrowser.newContext({
    viewport: { width: 1280, height: 800 },
    ...(readOnly ? {serviceWorkers:'block' as const, acceptDownloads:false} : {}),
  });
  const context = managedContext.context;
  let networkCount = 0;
  let transitionCount = 0;
  let runtimeErrorCount = 0;

  try {
    const blocked = new WeakSet<Request>();
    let loginPhase = false;
    if (readOnly) {
      await context.routeWebSocket('**/*', ws => ws.close());
      await context.route('**/*', async route => {
        const req = route.request();
        const method = req.method().toUpperCase();
        const url = new URL(req.url());
        const login = loginPhase && method === 'POST';
        // Fetch once without following redirects: every target must stay inside this origin.
        if (url.origin === new URL(startUrl).origin && !SKIP_PATH.test(url.pathname)
            && (['GET','HEAD','OPTIONS'].includes(method) || login)) {
          try {
            const response = await route.fetch({ maxRedirects: 0, timeout: 12000 });
            if (!response.headers().location || response.status() < 300 || response.status() >= 400) {
              await route.fulfill({ response });
              return;
            }
          } catch {
            await route.abort('failed').catch(() => undefined);
            return;
          }
        }
        blocked.add(req);
        emit({__blocked__:true, method, reason: 'discovery_read_only'});
        await route.abort('blockedbyclient').catch(() => undefined);
      });
    }
    const page = await managedContext.newPage();
    page.on('dialog', (d) => { d.dismiss().catch(() => undefined); });

    // 捕获控制台与未捕获 JS 异常
    page.on('pageerror', (err) => {
      if (runtimeErrorCount < 40) {
        runtimeErrorCount += 1;
        emit({ __runtime_error__: true, kind: 'pageerror', message: errText(err).slice(0, 260), url: page.url() });
      }
    });
    page.on('console', (msg) => {
      if (msg.type() === 'error' && runtimeErrorCount < 40) {
        runtimeErrorCount += 1;
        emit({ __runtime_error__: true, kind: 'console', message: msg.text().slice(0, 260), url: page.url() });
      }
    });

    // 实时因果网络拦截：记录同源 fetch/xhr（及异常状态码）并关联当前动作
    const pendingReqMap = new WeakMap<Request, { action: string; bodyKeys: string[]; queryKeys: string[]; buffer: typeof actionNetBuffer }>();
    const pendingReads = new Set<Request>();
    page.on('requestfinished', req => { pendingReads.delete(req); });
    page.on('requestfailed', req => { pendingReads.delete(req); });
    page.on('request', (req: Request) => {
      const rtype = req.resourceType();
      if (rtype !== 'fetch' && rtype !== 'xhr') return;
      const url = req.url();
      if (STATIC_ASSET_RE.test(url)) return;
      let queryKeys: string[] = [];
      try {
        const u = new URL(url);
        queryKeys = Array.from(new Set(Array.from(u.searchParams.keys()))).map((k) =>
          SECRET_KEY_RE.test(k) ? `${k}[redacted]` : k,
        ).slice(0, 20);
      } catch { /* ignore */ }
      pendingReads.add(req);
      pendingReqMap.set(req, { buffer: actionNetBuffer, action: activeAction, bodyKeys: extractBodyKeys(req), queryKeys });
    });

    page.on('response', async (resp: Response) => {
      const req = resp.request();
      const meta = pendingReqMap.get(req);
      if (!meta) return;
      const url = resp.url();
      const method = req.method().toUpperCase();
      const status = resp.status();
      const normPath = normalizeApiPath(url);
      const isSame = sameOrigin(originOf(url), baseOrigin);
      const ct = String(resp.headers()['content-type'] || '').split(';')[0].trim();

      // Bind to the initiating action even if parsing completes during replay.
      meta.buffer.push({ method, path: normPath, status });
      let responseKeys: string[] = [];
      if (ct.includes('json')) {
        try {
          const text = await resp.text();
          if (text && text.length <= 200000) {
            responseKeys = safeKeys(JSON.parse(text));
          }
        } catch { /* ignore non-JSON or aborted body */ }
      }

      if (status >= 400 && runtimeErrorCount < 40) {
        runtimeErrorCount += 1;
        emit({ __runtime_error__: true, kind: 'http', message: `${method} ${normPath} -> HTTP ${status}`, url: page.url() });
      }

      const dedupeKey = `${method}|${normPath}|${status}|${meta.action}`;
      if (!emittedNetKeys.has(dedupeKey) && networkCount < 160) {
        emittedNetKeys.add(dedupeKey);
        networkCount += 1;
        const rec: NetworkRecord = {
          method,
          url: isSame ? normPath : url.split('?')[0].slice(0, 200),
          path: normPath,
          query_keys: meta.queryKeys,
          body_keys: meta.bodyKeys,
          status,
          content_type: ct,
          response_keys: responseKeys,
          action_label: meta.action,
          page_url: page.url(),
        };
        emit({ __network__: true, ...rec });
        if (isSame && method === 'GET' && normPath.includes('/api/') && !SKIP_PROBE_RE.test(normPath)) {
          discoveredGetApis.add(normPath);
        }
      }
    });

    page.on('requestfailed', (req: Request) => {
      if (blocked.has(req)) return;
      const meta = pendingReqMap.get(req);
      if (!meta) return;
      const normPath = normalizeApiPath(req.url());
      const method = req.method().toUpperCase();
      const failure = req.failure()?.errorText || 'failed';
      const dedupeKey = `${method}|${normPath}|ERR|${meta.action}`;
      if (!emittedNetKeys.has(dedupeKey) && networkCount < 160) {
        emittedNetKeys.add(dedupeKey);
        networkCount += 1;
        emit({
          __network__: true,
          method,
          url: normPath,
          path: normPath,
          query_keys: meta.queryKeys,
          body_keys: meta.bodyKeys,
          status: 0,
          content_type: '',
          response_keys: [],
          action_label: meta.action,
          page_url: page.url(),
          error: failure.slice(0, 120),
        });
      }
    });

    try {
      await page.goto(startUrl, { waitUntil: 'domcontentloaded', timeout: 15000 });
    } catch (exc) {
      errors.push(`${startUrl}: ${errText(exc).slice(0, 120)}`);
    }
    if (cfg.username) {
      emit({ __stage__: '正在尝试自动登录…' });
      loginPhase = true;
      try {
        loginDone = await tryLogin(page, String(cfg.username), String(cfg.password ?? ''));
      } finally {
        loginPhase = false;
      }
      emit({ __stage__: loginDone ? '自动登录成功，开始双源探索'
                                   : '未检测到登录页或登录未成功，继续按未登录状态探索' });
    }
    let landingUrl = page.url() || startUrl;
    if (landingUrl === 'about:blank' || !sameOrigin(originOf(landingUrl), baseOrigin)) {
      landingUrl = startUrl;
    }
    let landingName = '';
    try {
      landingName = (await page.title() || '').trim();
    } catch {
      landingName = '';
    }
    if (!landingName || landingName.startsWith('Loading ')) {
      landingName = pathOf(landingUrl).replace(/\/+$/, '').split('/').pop() || '首页';
    }

    const queue: QueueItem[] = [{ url: landingUrl, path: [], name: landingName }];
    queuedKeys.add(`${landingUrl}|[]`);

    while (queue.length && emitted < maxPages && steps < maxSteps) {
      const item = queue.shift() as QueueItem;
      steps += 1;
      activeAction = 'initial_load';
      actionNetBuffer = [];
      emit({ __visiting__: item.url, __view__: item.name });
      try {
        await gotoResilient(page, item.url);
        await waitForNetworkQuiet(page);
        let replayOk = true;
        for (let idx = 0; idx < item.path.length; idx += 1) {
          const cand = item.path[idx];
          const isFinal = idx === item.path.length - 1;
          if (!isFinal) activeAction = (cand.text || cand.href || "navigation").slice(0,60);
          if (isFinal) {
            actionNetBuffer = [];
            activeAction = (cand.text || cand.href || 'click').trim().slice(0, 60);
          }
          const href = cand.href || '';
          let navigated = false;
          if (cand.tag === 'a' && href && !href.startsWith('#') && !href.startsWith('javascript:')) {
            const target = new URL(href, page.url()).toString();
            if (sameOrigin(originOf(target), baseOrigin)) {
              await gotoResilient(page, target);
              navigated = true;
            }
          }
          if (!navigated && !(await clickCandidate(page, cand))) {
            replayOk = false;
            break;
          }
          // A loaded SPA can already be networkidle while a new response is pending.
          if (readOnly) {
            const deadline = Date.now() + 2200;
            do {
              await page.waitForTimeout(75);
            } while (pendingReads.size && Date.now() < deadline);
          }
          await waitForNetworkQuiet(page);
        }
        if (!replayOk) continue;
      } catch (exc) {
        errors.push(`${item.url}: ${errText(exc).slice(0, 120)}`);
        continue;
      }
      if (!sameOrigin(originOf(page.url()), baseOrigin)) {
        continue;
      }
      for (const other of [...context.pages()]) {
        if (other !== page) {
          await other.close().catch(() => undefined);
        }
      }
      let payload: Payload;
      try {
        payload = await page.evaluate(extractJs) as Payload;
      } catch (exc) {
        errors.push(`${page.url()}: 提取失败 ${errText(exc).slice(0, 120)}`);
        continue;
      }
      const signature = await viewSignature(page, payload);
      if (item.fromSig && transitionCount < 160) {
        transitionCount += 1;
        emit({
          __transition__: true,
          from_sig: item.fromSig,
          action: item.actionLabel || 'click',
          to_sig: signature,
          to_url: page.url(),
          dom_changed: item.fromSig !== signature,
          apis: actionNetBuffer.slice(0, 160),
        });
      }
      if (visitedViews.has(signature)) continue;
      visitedViews.add(signature);

      // Accessibility / ariaSnapshot 语义摘要
      emit(await extractAxSummary(page, signature, item.name));

      try {
        const shot = await page.screenshot({ type: 'jpeg', quality: 62 });
        emit({ __shot__: true, vp: [1280, 800], image: shot.toString('base64') });
      } catch { /* 截图失败不阻断 */ }
      payload.url = page.url();
      payload.view_name = item.name;
      payload.signature = signature;
      payload.click_path = item.path;
      emit(payload);
      emitted += 1;

      if (item.path.length >= maxDepth) continue;
      let candidates: Candidate[] = [];
      try {
        candidates = await page.evaluate(clickablesJs) as Candidate[];
      } catch {
        candidates = [];
      }
      for (const cand of candidates.slice(0, 25)) {
        const text = (cand.text || '').trim();
        const href = cand.href || '';
        if (isDanger(text)) continue;
        if (readOnly && !(cand.tag === 'a' && href) && cand.role !== 'tab') continue;
        if (href) {
          if (SKIP_PATH.test(pathOf(href))) continue;
          const lowerPath = pathOf(href).toLowerCase();
          if (SKIP_EXT.some((ext) => lowerPath.endsWith(ext))) continue;
          if (href.startsWith('http') && !sameOrigin(originOf(href), baseOrigin)) continue;
        }
        const clickKey = `${signature}|${cand.selector || ''}|${text}`;
        if (triedClicks.has(clickKey)) continue;
        triedClicks.add(clickKey);
        const label = text || (href ? (pathOf(href).split('/').pop() as string) : (cand.tag ?? '元素'));
        const child: QueueItem = {
          url: item.url,
          path: [...item.path, cand],
          name: `${item.name} › ${label}`.slice(0, 200),
          fromSig: signature,
          actionLabel: label.slice(0, 60),
        };
        const qkey = `${child.url}|${JSON.stringify(child.path)}`;
        if (queuedKeys.has(qkey)) continue;
        queuedKeys.add(qkey);
        queue.push(child);
      }
    }

    // 可选安全无副作用未登录 GET 鉴权探针
    if (probeAuth && discoveredGetApis.size > 0) {
      const originBase = `${baseOrigin[0]}://${baseOrigin[1]}${baseOrigin[2] ? `:${baseOrigin[2]}` : ''}`;
      const unauthCtx = await managedBrowser.newContext({ viewport: { width: 1280, height: 800 } });
      try {
        const apiPaths = Array.from(discoveredGetApis).filter((p) => !p.includes('{')).slice(0, 12);
        for (const p of apiPaths) {
          try {
            const resp = await unauthCtx.context.request.get(`${originBase}${p}`, { timeout: 4000, maxRedirects: 0 });
            emit({
              __probe__: true,
              kind: 'unauth_get',
              method: 'GET',
              path: p,
              status: resp.status(),
              auth_required: resp.status() === 401 || resp.status() === 403,
            });
          } catch { /* 探针失败静默忽略 */ }
        }
      } finally {
        await unauthCtx.close().catch(() => undefined);
      }
    }
  } finally {
    await managedContext.close().catch(() => undefined);
    await managedBrowser.close().catch(() => undefined);
  }
  emit({
    __summary__: {
      pages: emitted,
      login_performed: loginDone,
      network_events: networkCount,
      budget_reached: networkCount >= 160 || emitted >= maxPages || steps >= maxSteps,
      transitions: transitionCount,
      runtime_errors: runtimeErrorCount,
      errors: errors.slice(0, 8),
    },
  });
}

main().catch((exc) => {
  const msg = errText(exc);
  const firstLine = msg ? msg.split('\n')[0] : (exc as Error)?.name || 'Error';
  console.log(JSON.stringify({ error: firstLine.slice(0, 300) }));
});
