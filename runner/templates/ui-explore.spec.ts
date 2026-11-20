/**
 * ui-explore.spec.ts — UI 层探索式测试模板
 *
 * 随机点击 + 边界输入 + 页面错误采集；固定随机种子（LCG）保证可复现。
 * 安全边界：只操作当前页面内的元素，跳过危险操作词（删除/支付/退出/注销/卸载/清空）
 * 与外部链接，不主动跨站导航；意外跳转记证据并返回原页面。
 *
 * 本文件是模板（文档/手工使用）；平台端点
 * POST /api/testcases/<id>/run-ui-explore 生成的 spec 与它逻辑一致，只是把
 * 地址/种子/点击次数写成字面量（仍可被环境变量覆盖）。
 *
 * 本地手工运行：
 *   BASE_URL=http://127.0.0.1:8000 UI_EXPLORE_SEED=1 UI_EXPLORE_CLICKS=10 \
 *     npx playwright test templates/ui-explore.spec.ts
 * 或把本文件内容作为 files[0].content POST 给 runner 的 /jobs。
 *
 * 环境变量：
 *   BASE_URL              被测页面地址（默认 http://127.0.0.1:8000）
 *   UI_EXPLORE_SEED       随机种子（默认 1）
 *   UI_EXPLORE_CLICKS     点击次数上限（默认 10，1~50）
 *   UI_EXPLORE_STRICT     1=无 pageerror/5xx/requestfailed 才通过（默认）；0=宽松，只出证据
 *
 * 证据：附件 ui-explore-evidence（JSON）+ 标准输出 [ui-explore] 摘要行。
 */
import { test, expect, type Locator, type Page } from '@playwright/test';

const BASE_URL = process.env.BASE_URL || 'http://127.0.0.1:8000';
const SEED = Number(process.env.UI_EXPLORE_SEED ?? 1);
const CLICKS = Number(process.env.UI_EXPLORE_CLICKS ?? 10);
const STRICT = (process.env.UI_EXPLORE_STRICT ?? '1') !== '0';

// 危险操作词：命中即跳过（中英文常见变体）
const DANGER_WORDS = ['删除', '支付', '退出', '注销', '卸载', '清空',
                      'delete', 'remove', 'pay', 'logout', 'sign out',
                      'uninstall', 'clear'];
const CLICKABLE = 'button, a, [role="button"], input[type="button"], input[type="submit"], input[type="reset"]';
const FILLABLE = 'input:not([type="button"]):not([type="submit"]):not([type="reset"]):not([type="checkbox"]):not([type="radio"]):not([type="file"]):not([type="hidden"]), textarea';
// 边界输入：空 / 超长 / 特殊字符 / 注入样本 / emoji
const BOUNDARY_TEXTS = ['', 'A'.repeat(512), '<script>alert(1)</script>', "'; DROP TABLE users;--",
                        '😀🚀 中文边界', '-1', '0', '9'.repeat(64), '%00%0d%0a'];
const MAX_CLICKS = 50;

// 固定随机种子（线性同余 LCG）：与语言/版本无关，同一 seed 序列一致
function makeRng(seed: number): () => number {
  let state = (seed >>> 0) || 1;
  return (): number => {
    state = (Math.imul(state, 1664525) + 1013904223) >>> 0;
    return state / 4294967296;
  };
}

function originOf(raw: string): string {
  const matched = /^https?:\/\/[^/]+/i.exec(raw || '');
  return matched ? matched[0].toLowerCase() : '';
}

const HOME_ORIGIN = originOf(BASE_URL);

function hasDangerWord(text: string): boolean {
  const lower = (text || '').toLowerCase();
  if (!lower) return false;
  return DANGER_WORDS.some((word) => lower.includes(word));
}

function isExternalLink(href: string, target: string, home: string): boolean {
  const raw = (href || '').trim();
  if (target && target.trim().toLowerCase() === '_blank') return true;
  if (!raw) return false;
  const lower = raw.toLowerCase();
  if (lower.startsWith('mailto:') || lower.startsWith('tel:') || lower.startsWith('javascript:')) return true;
  if (lower.startsWith('//')) return true;
  if (!/^https?:\/\//i.test(lower)) return false;   // 站内相对链接，允许
  return !home || originOf(lower) !== home;          // 绝对链接且不同源 -> 外部
}

function pushCapped(bucket: string[], value: string, limit = 50): void {
  if (bucket.length < limit) bucket.push((value || '').slice(0, 500));
}

interface Evidence {
  seed: number;
  clicks: number;
  fills: number;
  page_errors: string[];
  console_errors: string[];
  request_failures: string[];
  server_errors: string[];
  clicked: string[];
  skipped: string[];
  fill_attempts: { index: number; chars: number }[];
}

interface Candidate {
  locator: Locator;
  label: string;
}

async function readLabel(locator: Locator): Promise<string> {
  const parts: string[] = [];
  const push = (value: string | null | undefined): void => {
    if (value && value.trim()) parts.push(value.trim());
  };
  try { push(await locator.innerText()); } catch { /* 元素可能已分离 */ }
  try { push(await locator.getAttribute('aria-label')); } catch { /* ignore */ }
  try { push(await locator.getAttribute('title')); } catch { /* ignore */ }
  try { push(await locator.inputValue()); } catch { /* 非输入元素 */ }
  return parts.join(' ').slice(0, 120);
}

/** 每轮重新采集：点击可能改变 DOM，不复用旧索引 */
async function collectCandidates(page: Page, evidence: Evidence): Promise<Candidate[]> {
  const found = page.locator(CLICKABLE);
  const total = Math.min(await found.count().catch(() => 0), 200);
  const candidates: Candidate[] = [];
  for (let i = 0; i < total; i += 1) {
    const locator = found.nth(i);
    let visible = false;
    try { visible = await locator.isVisible(); } catch { visible = false; }
    if (!visible) continue;
    let enabled = true;
    try { enabled = await locator.isEnabled(); } catch { enabled = true; }
    if (!enabled) continue;
    const label = await readLabel(locator);
    const href = (await locator.getAttribute('href').catch(() => null)) || '';
    const target = (await locator.getAttribute('target').catch(() => null)) || '';
    if (hasDangerWord(label) || hasDangerWord(href)) {
      pushCapped(evidence.skipped, `危险文本，已跳过：${label || href}`);
      continue;
    }
    if (isExternalLink(href, target, HOME_ORIGIN)) {
      pushCapped(evidence.skipped, `外部链接，已跳过：${href || target}`);
      continue;
    }
    candidates.push({ locator, label: label || (href || '(无文本元素)') });
  }
  return candidates;
}

test(`UI 探索式测试 seed=${SEED} clicks=${CLICKS}`, async ({ page }) => {
  const evidence: Evidence = {
    seed: SEED, clicks: 0, fills: 0,
    page_errors: [], console_errors: [], request_failures: [], server_errors: [],
    clicked: [], skipped: [], fill_attempts: [],
  };
  const clickLimit = Math.max(1, Math.min(CLICKS || 10, MAX_CLICKS));

  // 页面错误采集：未捕获异常 / console error / 请求失败 / 5xx
  page.on('pageerror', (err) => pushCapped(evidence.page_errors, String((err as Error).stack ?? err)));
  page.on('console', (msg) => {
    if (msg.type() === 'error') pushCapped(evidence.console_errors, msg.text());
  });
  page.on('requestfailed', (req) => {
    const reason = req.failure()?.errorText ?? '';
    pushCapped(evidence.request_failures, `${req.method()} ${req.url()} ${reason}`);
  });
  page.on('response', (resp) => {
    if (resp.status() >= 500) pushCapped(evidence.server_errors, `${resp.status()} ${resp.url()}`);
  });

  if (!BASE_URL) test.skip(true, '未提供 BASE_URL：探索式测试必须打到真实页面');

  const rng = makeRng(SEED);
  await page.goto(BASE_URL, { waitUntil: 'load', timeout: 15000 });
  await page.waitForLoadState('networkidle', { timeout: 5000 }).catch(() => undefined);

  // 1) 随机点击可交互元素
  for (let i = 0; i < clickLimit; i += 1) {
    const candidates = await collectCandidates(page, evidence);
    if (!candidates.length) {
      pushCapped(evidence.skipped, '当前页面没有可点击的候选元素');
      break;
    }
    const picked = candidates[Math.floor(rng() * candidates.length)];
    try {
      await picked.locator.click({ timeout: 1500, noWaitAfter: true });
      evidence.clicks += 1;
      pushCapped(evidence.clicked, picked.label);
    } catch (err) {
      pushCapped(evidence.skipped, `点击失败：${picked.label} — ${(err as Error).message}`);
    }
    await page.waitForTimeout(120);
    const nowOrigin = originOf(page.url());
    if (nowOrigin && HOME_ORIGIN && nowOrigin !== HOME_ORIGIN) {
      pushCapped(evidence.skipped, `发生跨站跳转，已返回：${page.url()}`);
      await page.goto(BASE_URL, { waitUntil: 'load', timeout: 10000 }).catch(() => undefined);
    }
  }

  // 2) 边界文本输入（空 / 超长 / 特殊字符）
  const fillables = page.locator(FILLABLE);
  const fillCount = Math.min(await fillables.count().catch(() => 0), 20);
  for (let i = 0; i < fillCount; i += 1) {
    const field = fillables.nth(i);
    let visible = false;
    let editable = false;
    try { visible = await field.isVisible(); } catch { visible = false; }
    try { editable = await field.isEditable(); } catch { editable = false; }
    if (!visible || !editable) continue;
    const text = BOUNDARY_TEXTS[Math.floor(rng() * BOUNDARY_TEXTS.length)];
    try {
      await field.fill(text, { timeout: 1500 });
      evidence.fills += 1;
      evidence.fill_attempts.push({ index: i, chars: text.length });
    } catch (err) {
      pushCapped(evidence.skipped, `输入失败：第 ${i} 个输入框 — ${(err as Error).message}`);
    }
  }

  // 3) 证据与断言
  const summary = `[ui-explore] url=${page.url()} seed=${SEED} clicks=${evidence.clicks} fills=${evidence.fills} `
    + `pageerror=${evidence.page_errors.length} console_error=${evidence.console_errors.length} `
    + `requestfailed=${evidence.request_failures.length} 5xx=${evidence.server_errors.length} `
    + `strict=${STRICT ? 1 : 0}`;
  console.log(summary);
  for (const line of evidence.page_errors) console.log(`[ui-explore] pageerror: ${line}`);
  for (const line of evidence.server_errors) console.log(`[ui-explore] 5xx: ${line}`);
  for (const line of evidence.request_failures) console.log(`[ui-explore] requestfailed: ${line}`);
  await test.info().attach('ui-explore-evidence', {
    body: JSON.stringify(evidence, null, 2),
    contentType: 'application/json',
  });

  if (!STRICT) return;   // 宽松模式：只出证据，不判失败

  expect(evidence.page_errors, `页面存在未捕获异常：${evidence.page_errors[0] ?? ''}`).toEqual([]);
  expect(evidence.server_errors, `出现 5xx 响应：${evidence.server_errors[0] ?? ''}`).toEqual([]);
  expect(evidence.request_failures, `存在失败请求：${evidence.request_failures[0] ?? ''}`).toEqual([]);
});
