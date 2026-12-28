/**
 * 自动爬取与双源运行时采集执行体（独立进程运行）：
 * Playwright 通过唯一 browserManager 启动受管 Chromium，自动登录后执行
 * **点击驱动探索**，同时输出：
 * 1. 兼容元素库的既有 JSONL 事件（__visiting__ / __shot__ / __stage__ / __summary__ / 逐视图 payload）；
 * 2. 双源需求挖掘新事件：
 *    - __network__：请求开始时的观察窗口（时间关联，不等于业务因果）（方法/模板路径/参数键/状态码/响应结构键，脱敏零凭据）；
 *    - __transition__：SPA 状态流转图边（from_sig -> action -> to_sig + 请求编号 + 可见状态是否变化）；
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

const DISCOVERY_PROTOCOL = 'runtime_observation_v2';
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

function normalizeApiPath(rawUrl: string, typed = false): string {
  try {
    const u = new URL(rawUrl);
    const segs = u.pathname.split('/').map((seg) => {
      if (!seg) return '';
      if (/^\d+$/.test(seg)) return typed ? '{int}' : '{id}';
      if (/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(seg)) return '{uuid}';
      if (/^[0-9a-f]{24,}$/i.test(seg)) return typed ? '{hex}' : '{id}';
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

/** One ID per observed execution, not per control label. Timing alone never proves a rule. */
type ActionKind = 'page_load' | 'route_navigation' | 'ui_click' | 'replay' | 'background' | 'login';
type RequestOutcome = 'response' | 'http_error' | 'transport_failure';
interface ApiObservation {
  request_id: string;
  method: string;
  path: string;
  path_template: string;
  status: number;
  outcome: RequestOutcome;
}
interface Window {
  id: string;
  kind: ActionKind;
  label: string;
  apis: ApiObservation[];
  inFlight: Set<string>;
}
function publicPageUrl(raw: string): string {
  try { const u = new URL(raw); return u.origin + u.pathname; } catch { return ''; }
}
function windowFields(scope: Window | null) {
  return {
    action_id: scope?.id || null,
    action_kind: scope?.kind || 'background',
    action_label: scope?.label || '',
    association: scope && ['route_navigation', 'ui_click', 'replay'].includes(scope.kind)
      ? 'time_window' : 'page_observation',
  };
}

interface SampledState { signature: string; visible: string; url: string }
async function sampleState(page: Page, payload: Payload): Promise<SampledState> {
  const visible = await page.evaluate(() => {
    const body = document.body;
    if (!body) return null;
    // Capture selected/expanded states as well as visible text, never collect input values.
    const roles = Array.from(body.querySelectorAll('[aria-selected], [aria-expanded], [aria-checked]'))
      .filter(el => el.getClientRects().length > 0).slice(0, 100)
      .map(el => [el.getAttribute('role'), el.getAttribute('aria-selected'),
        el.getAttribute('aria-expanded'), el.getAttribute('aria-checked')]);
    return { facts: [body.innerText.replace(/\s+/g, ' ').slice(0, 4000), roles], url: location.href };
  }).catch(() => null);
  if (!visible) throw new Error('无法读取当前可见状态');
  const names = (payload.elements || []).map(e => e?.name ?? '').sort();
  const hash = (s: string) => crypto.createHash('sha256').update(s).digest('hex').slice(0, 16);
  const fingerprint = hash(JSON.stringify([visible.facts, names]));
  const digest = hash(JSON.stringify([visible.url, fingerprint]));
  // Route/query/fragment contribute to identity only via the digest. Do not print query values.
  return { signature: `${publicPageUrl(visible.url)}#${digest}`, visible: fingerprint, url: visible.url };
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
    url: publicPageUrl(page.url()),
    view_name: viewName,
    ...stats,
    aria_excerpt: ariaExcerpt,
  };
}

class DocumentError extends Error {
  constructor(readonly status: number) { super(`页面返回 HTTP ${status}`); }
}
async function gotoResilient(page: Page, url: string): Promise<void> {
  const go = async () => {
    const response = await page.goto(url, { waitUntil: 'domcontentloaded', timeout: 20000 });
    if (response && response.status() >= 400) throw new DocumentError(response.status());
  };
  try {
    await go();
  } catch (exc) {
    if (!errText(exc).includes('interrupted by another navigation')) throw exc;
    await page.waitForLoadState('domcontentloaded', { timeout: 15000 }).catch(() => undefined);
    await go();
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

async function liveCandidate(page: Page, cand: Candidate): Promise<Locator | null> {
  if (!cand.selector) return null;
  const loc = await uniqueVisibleLocator(page.locator(cand.selector));
  if (!loc || !await loc.isEnabled().catch(() => false)) return null;
  const matches = await loc.evaluate((el, expected) => {
    const tag = el.tagName.toLowerCase();
    const role = el.getAttribute('role') || '';
    if (tag !== expected.tag || (tag !== 'a' && (role !== 'tab' || el.closest('form')))) return false;
    if (el.hasAttribute('download') || el.getAttribute('aria-disabled') === 'true') return false;
    const label = el.getAttribute('aria-label') || (el as HTMLElement).innerText || el.textContent || '';
    const text = (label.split('\n').map(s => s.trim()).find(Boolean) || '').replace(/\s+/g, ' ').slice(0, 40);
    return text === expected.text && (tag !== 'a' || el.getAttribute('href') === expected.href);
  }, cand).catch(() => false);
  return matches ? loc : null;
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
  const readOnly = cfg.discovery_read_only !== false;
  const probeAuth = !readOnly && cfg.probe_auth === true;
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
  let active: Window | null = null;
  let actionSeq = 0;
  let requestSeq = 0;
  let omittedNetworks = 0;
  let omittedGaps = 0;
  let gapCount = 0;
  const gapCounts: Record<string, number> = {};
  const begin = (kind: ActionKind, label: string): Window =>
    (active = { id: `a${++actionSeq}`, kind, label, apis: [], inFlight: new Set() });
  const gap = (reason: string, scope: Window | null, extra: Record<string, unknown> = {}) => {
    gapCounts[reason] = (gapCounts[reason] || 0) + 1;
    if (++gapCount <= 80) emit({ __runtime_gap__: true, reason, ...windowFields(scope), ...extra });
    else omittedGaps += 1;
  };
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

  const decoding = new Set<Promise<void>>();
  let closing = false;
  try {
    const blocked = new WeakSet<Request>();
    const deniedUrls = new Set<string>();
    if (readOnly) {
      await context.routeWebSocket('**/*', ws => ws.close());
      await context.route('**/*', async route => {
        const req = route.request();
        const initiating = active;
        const method = req.method().toUpperCase();
        const url = new URL(req.url());
        // Fetch once without following redirects: every target must stay inside this origin.
        const local = url.origin === new URL(startUrl).origin;
        let reason = !local ? 'outside_origin' : !['GET','HEAD','OPTIONS'].includes(method) ? 'write_not_allowed' : 'unsafe_route';
        if (local && !SKIP_PATH.test(url.pathname) && !SKIP_PROBE_RE.test(url.pathname)
            && ['GET','HEAD','OPTIONS'].includes(method)) {
          try {
            const response = await route.fetch({ maxRedirects: 0, timeout: 12000 });
            if (!response.headers().location || response.status() < 300 || response.status() >= 400) {
              await route.fulfill({ response });
              return;
            }
            reason = 'redirect_not_followed';
          } catch {
            await route.abort('failed').catch(() => undefined);
            return;
          }
        }
        blocked.add(req);
        if (deniedUrls.size < 160) deniedUrls.add(req.url());
        emit({__blocked__:true, method, reason, ...windowFields(initiating), target_scope:local ? 'same_origin' : 'outside_origin',
          ...(local ? {target_path:normalizeApiPath(req.url())} : {})});
        await route.abort('blockedbyclient').catch(() => undefined);
      });
    }
    const page = await managedContext.newPage();
    page.on('dialog', (d) => { d.dismiss().catch(() => undefined); });

    // 捕获控制台与未捕获 JS 异常
    page.on('pageerror', (err) => {
      if (runtimeErrorCount < 40) {
        runtimeErrorCount += 1;
        emit({ __runtime_error__: true, kind: 'pageerror', message: errText(err).slice(0, 260), url: publicPageUrl(page.url()), ...windowFields(active) });
      }
    });
    page.on('console', (msg) => {
      // Chrome logs our own policy denial too. Keep it as a blocked observation, not an app exception.
      if (readOnly && deniedUrls.has(msg.location().url) && /net::ERR_BLOCKED_BY_CLIENT/.test(msg.text())) return;
      if (msg.type() === 'error' && runtimeErrorCount < 40) {
        runtimeErrorCount += 1;
        emit({ __runtime_error__: true, kind: 'console', message: msg.text().slice(0, 260), url: publicPageUrl(page.url()), ...windowFields(active) });
      }
    });

    // Freeze the observation window at request start. A later response must not migrate to another button.
    interface Pending {
      scope: Window | null;
      requestId: string;
      pageUrl: string;
      queryKeys: string[];
      queryComplete: boolean;
      bodyKeys: string[];
      hasResponse: boolean;
    }
    const pending = new WeakMap<Request, Pending>();
    page.on('request', (req: Request) => {
      const url = req.url();
      if (!['fetch', 'xhr'].includes(req.resourceType()) || STATIC_ASSET_RE.test(url)
          || !sameOrigin(originOf(url), baseOrigin)) return;
      const keys = [...new Set(new URL(url).searchParams.keys())];
      const id = `r${++requestSeq}`;
      active?.inFlight.add(id);
      pending.set(req, {
        scope: active, requestId: id, pageUrl: publicPageUrl(page.url()),
        queryKeys: keys.slice(0, 20).map(k => SECRET_KEY_RE.test(k) ? `${k}[redacted]` : k),
        queryComplete: keys.length <= 20 && keys.every(k => !SECRET_KEY_RE.test(k)),
        bodyKeys: extractBodyKeys(req), hasResponse: false,
      });
    });

    function finished(req: Request) {
      const meta = pending.get(req);
      if (meta) meta.scope?.inFlight.delete(meta.requestId);
    }
    page.on('requestfinished', finished);
    page.on('requestfailed', finished);
    // A previously loaded SPA may already be 'networkidle'. Wait for this window's own requests,
    // with a deadline for long polls. Background traffic cannot hold the crawl open forever.
    async function settle(scope: Window) {
      await waitForNetworkQuiet(page);
      if (!scope.inFlight.size) return;
      await new Promise<void>(resolve => {
        const done = () => { clearTimeout(timer); page.off('requestfinished', check); page.off('requestfailed', check); resolve(); };
        const check = () => { if (!scope.inFlight.size) done(); };
        const timer = setTimeout(done, 1200);
        page.on('requestfinished', check); page.on('requestfailed', check);
        check();
      });
    }

    function record(req: Request, meta: Pending, status: number, outcome: RequestOutcome, ct = '') {
      const method = req.method().toUpperCase();
      const path = normalizeApiPath(req.url());
      const path_template = normalizeApiPath(req.url(), true);
      const fin = meta.scope?.kind === 'ui_click' || meta.scope?.kind === 'route_navigation';
      // Keep page-load/prefix replays from exhausting the budget on repeated bootstrap requests.
      // Never collapse two different executions of a final user-facing control with the same label.
      const key = JSON.stringify([fin ? meta.scope!.id : meta.scope?.kind || 'background',
        meta.pageUrl, method, path, path_template, meta.queryKeys, status, outcome]);
      if (!fin && emittedNetKeys.has(key)) return null;
      if (networkCount >= 160) { omittedNetworks++; return null; }
      emittedNetKeys.add(key);
      networkCount++;
      const obs = { request_id: meta.requestId, method, path, path_template, status, outcome };
      meta.scope?.apis.push(obs);
      return {
        ...obs, same_origin: true, url: path, page_url: meta.pageUrl, content_type: ct,
        ...windowFields(meta.scope), body_keys: meta.bodyKeys, query_keys: meta.queryKeys,
        query_keys_complete: meta.queryComplete,
      };
    }
    page.on('response', (resp: Response) => {
      const req = resp.request();
      const meta = pending.get(req);
      if (!meta || blocked.has(req)) return;
      meta.hasResponse = true;
      const status = resp.status();
      const ct = String(resp.headers()['content-type'] || '').split(';')[0].trim();
      const rec = record(req, meta, status, status >= 400 ? 'http_error' : 'response', ct);
      if (status >= 400 && runtimeErrorCount < 40) {
        runtimeErrorCount++;
        emit({ __runtime_error__: true, kind: 'http', message: `${req.method()} ${normalizeApiPath(req.url())} -> HTTP ${status}`,
          request_id: rec?.request_id || null, url: meta.pageUrl, ...windowFields(meta.scope) });
      }
      if (!rec) return;
      const decode = async () => {
        let responseKeys: string[] = [];
        let bodyCapture = 'not_json';
        if (ct.includes('json')) {
          bodyCapture = 'unavailable';
          try {
            const text = await resp.text();
            if (text && text.length <= 200000) {
              responseKeys = safeKeys(JSON.parse(text));
              bodyCapture = 'keys_only';
            }
          } catch { /* A response is still an observation, not proof of a valid payload. */ }
        }
        emit({ __network__: true, ...rec, response_keys: responseKeys, body_capture: bodyCapture });
      };
      const task = decode();
      decoding.add(task);
      void task.finally(() => decoding.delete(task));
      if (rec.method === 'GET' && rec.path.includes('/api/') && !SKIP_PROBE_RE.test(rec.path)) {
        discoveredGetApis.add(rec.path);
      }
    });
    page.on('requestfailed', (req: Request) => {
      const meta = pending.get(req);
      if (!meta || blocked.has(req) || meta.hasResponse) return;
      if (closing) { gap('observation_ended', meta.scope); return; }
      const rec = record(req, meta, 0, 'transport_failure');
      if (rec) emit({ __network__: true, ...rec, response_keys: [], body_capture: 'no_response',
        error: (req.failure()?.errorText || 'failed').slice(0, 120) });
    });

    const initial = begin('page_load', '');
    let landingReady = false;
    try {
      await gotoResilient(page, startUrl);
      await settle(initial);
      landingReady = true;
    } catch (exc) {
      gap(exc instanceof DocumentError ? 'navigation_http_error' : 'entry_not_reached', initial,
        exc instanceof DocumentError ? {status:exc.status} : {});
      errors.push(`${publicPageUrl(startUrl)}: ${errText(exc).split('\n')[0].slice(0, 120)}`);
    }
    active = null;
    if (readOnly && (cfg.auth_requested || cfg.username || cfg.probe_auth)) gap('auth_not_exercised_in_read_only_mode', null);
    if (cfg.username && !readOnly) {
      emit({ __stage__: '正在尝试自动登录…' });
      begin('login', '');
      try {
        loginDone = await tryLogin(page, String(cfg.username), String(cfg.password ?? ''));
      } finally {
        active = null;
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
      let observed: { scope: Window; before: SampledState } | null = null;
      emit({ __visiting__: publicPageUrl(item.url), __view__: item.name });
      try {
        // Reuse the already observed first page; an immediate second goto aborts its real app requests.
        if (!(steps === 1 && landingReady && page.url() === item.url)) {
          const load = begin('page_load', '');
          await gotoResilient(page, item.url);
          await settle(load);
        }
        active = null;
        let replayOk = true;
        for (let idx = 0; idx < item.path.length; idx++) {
          const cand = item.path[idx];
          const final = idx === item.path.length - 1;
          const label = (cand.text || pathOf(cand.href || '') || 'click').trim().slice(0, 60);
          const href = cand.href || '';
          const target = cand.tag === 'a' && href ? new URL(href, page.url()) : null;
          const direct = target && !href.startsWith('#') && ['http:', 'https:'].includes(target.protocol)
            && sameOrigin(originOf(target.href), baseOrigin);
          const before = final ? await sampleState(page, await page.evaluate(extractJs) as Payload) : null;
          const control = readOnly ? await liveCandidate(page, cand) : null;
          if (readOnly && (!control || (target && !sameOrigin(originOf(target.href), baseOrigin)))) {
            gap('control_unavailable', null, {action_label: label, from_sig: before?.signature || ''});
            replayOk = false;
            break;
          }
          const scope = begin(!final ? 'replay' : direct ? 'route_navigation' : 'ui_click', label);
          if (before) observed = {scope, before};
          if (direct) {
            // Visiting an href does not exercise the anchor's click handler.
            await gotoResilient(page, target.href);
          } else if (control) {
            await control.click({ timeout: 2500 });
          } else if (!await clickCandidate(page, cand)) {
            gap('action_not_completed', scope);
            replayOk = false;
            break;
          }
          await settle(scope);
          active = null;
        }
        if (!replayOk) continue;
      } catch (exc) {
        gap(exc instanceof DocumentError ? 'navigation_http_error' : 'action_or_visit_failed', active,
          exc instanceof DocumentError ? {status:exc.status} : {});
        errors.push(`${publicPageUrl(item.url)}: ${errText(exc).split('\n')[0].slice(0, 120)}`);
        continue;
      } finally {
        active = null;
      }
      if (!sameOrigin(originOf(page.url()), baseOrigin)) {
        gap('outside_origin', observed?.scope || null);
        continue;
      }
      for (const other of [...context.pages()]) {
        if (other !== page) {
          await other.close().catch(() => undefined);
        }
      }
      let payload: Payload;
      let after: SampledState;
      try {
        payload = await page.evaluate(extractJs) as Payload;
        after = await sampleState(page, payload);
      } catch (exc) {
        gap('state_unavailable', observed?.scope || null);
        errors.push(`${publicPageUrl(page.url())}: 提取失败 ${errText(exc).slice(0, 120)}`);
        continue;
      }
      const signature = after.signature;
      if (observed && transitionCount < 160) {
        transitionCount++;
        const changed = observed.before.visible !== after.visible;
        const state = observed.before.url !== after.url ? 'route' : changed ? 'visible_state' : 'none';
        emit({
          __transition__: true, ...windowFields(observed.scope), from_sig: observed.before.signature,
          action: observed.scope.label, to_sig: signature, to_url: publicPageUrl(page.url()),
          state_change: state, dom_changed: changed, apis: observed.scope.apis.slice(),
          pending_at_snapshot: observed.scope.inFlight.size, assertion_result: 'not_checked',
          // No assertion or causal attribution can be inferred from a navigation, 200, or DOM delta.
          rule_verified: false,
        });
      }
      if (visitedViews.has(signature)) continue;
      visitedViews.add(signature);

      // Accessibility / ariaSnapshot 语义摘要
      emit({ ...await extractAxSummary(page, signature, item.name), reached_by: observed?.scope.id || null });

      try {
        const shot = await page.screenshot({ type: 'jpeg', quality: 62 });
        emit({ __shot__: true, vp: [1280, 800], image: shot.toString('base64') });
      } catch { /* 截图失败不阻断 */ }
      payload.url = publicPageUrl(page.url());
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
        if (isDanger(text) || (readOnly && !(cand.tag === 'a' && href) && cand.role !== 'tab')) {
          if (readOnly) gap('control_not_exercised', null, {action_label: text.slice(0,60), from_sig: signature});
          continue;
        }
        if (href) {
          if (SKIP_PATH.test(pathOf(href))) continue;
          const lowerPath = pathOf(href).toLowerCase();
          if (SKIP_EXT.some((ext) => lowerPath.endsWith(ext))) continue;
          if (readOnly) {
            let target: URL;
            try { target = new URL(href, page.url()); } catch { continue; }
            if (!['http:', 'https:'].includes(target.protocol) || target.username || target.password
                || !sameOrigin(originOf(target.href), baseOrigin) || SKIP_PROBE_RE.test(target.pathname)) {
              gap('link_not_exercised', null, {action_label: text.slice(0,60), from_sig: signature});
              continue;
            }
          } else if (href.startsWith('http') && !sameOrigin(originOf(href), baseOrigin)) continue;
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
    if (queue.length) gap('unvisited_queue', null, {count: queue.length});
  } finally {
    closing = true;
    // Closing releases outstanding reads; emit all response records before the summary.
    await managedContext.close().catch(() => undefined);
    await Promise.allSettled([...decoding]);
    await managedBrowser.close().catch(() => undefined);
  }
  emit({
    __summary__: {
      pages: emitted,
      login_performed: loginDone,
      network_events: networkCount,
      budget_reached: networkCount >= 160 || emitted >= maxPages || steps >= maxSteps,
      transitions: transitionCount,
      observations_version: 2, observation_protocol: DISCOVERY_PROTOCOL, gap_counts: gapCounts, omitted_gap_details: omittedGaps,
      omitted_network_observations: omittedNetworks,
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
