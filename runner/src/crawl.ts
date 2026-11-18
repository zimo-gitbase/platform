/**
 * 自动爬取执行体（独立进程运行）：Playwright 打开被测系统，自动登录后做
 * **点击驱动探索**——像真人一样逐个点击菜单、页签、按钮切换视图，每到达一个
 * 新视图就把该视图的元素单独抓成一页（视图 = 网址 + 点击路径 + 内容签名）。
 *
 * 由 Django 的 Python 版 crawl_runner.py 忠实移植（迁移第二步：爬虫 TS 化），
 * 行为契约与事件协议与 Python 版完全一致，后端编排层可无感切换。
 *
 * 配置来自 argv[2] 的 JSON 文件：
 * {start_url, max_pages, max_depth(点击层数), extract_js_source, clickables_js_source,
 *  extract_js, clickables_js, username, password}
 * 源码字段（*_source）优先；否则读路径字段指向的文件。
 * 安全边界：只在同源内活动；危险动作（删除/退出/保存/提交/支付/确认等）与表单内
 * 按钮一律不点；原生弹窗自动取消；新开的标签页随手关闭。
 * 进度通过 stdout 的 JSONL 输出：__visiting__/__stage__/__summary__ 与逐视图 payload。
 *
 * 用法：node dist/crawl.js <cfg.json 路径>
 */
import * as fs from 'fs';
import * as crypto from 'crypto';
import { chromium, Page } from '@playwright/test';

const SKIP_PATH = /(logout|signout|sign-out|log-out|delete|remove|destroy|exit)/i;
const SKIP_EXT = ['.pdf', '.zip', '.png', '.jpg', '.jpeg', '.gif', '.svg', '.ico',
  '.css', '.js', '.mp4', '.xlsx', '.docx', '.pptx'];
const LOGIN_TEXT = /(登录|登陆|log\s*in|sign\s*in)/i;
// 危险/无意义点击：精确匹配直接拦；短文本含这些词也拦（长菜单名如「订单管理」不受影响）
const DANGER_EXACT = new Set(['删除', '删', '退出', '退出登录', '登出', '注销', '保存', '提交',
  '支付', '付款', '下单', '发布', '发送', '清空', '重置', '确认',
  '确定', '确认删除', '确定删除', '关闭', '取消', '返回',
  'delete', 'remove', 'logout', 'log out', 'sign out', 'submit',
  'save', 'pay', 'publish', 'send', 'reset', 'clear', 'confirm',
  'ok', 'close', 'cancel', 'back']);
const DANGER_SUBSTR = ['删除', '退出', '注销', '登出', '支付', '清空'];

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

/** 取 href 的路径部分（等价于 Python urlparse(href).path，兼容相对地址）。 */
function pathOf(href: string): string {
  try {
    return new URL(href).pathname;
  } catch {
    return href.split(/[?#]/)[0];
  }
}

function emit(obj: unknown): void {
  console.log(JSON.stringify(obj));
}

function errText(exc: unknown): string {
  if (exc instanceof Error) return exc.message;
  return String(exc);
}

async function tryLogin(page: Page, username: string, password: string): Promise<boolean> {
  /** 在当前页（或点开登录入口后）自动填表登录。成功返回 true。 */
  try {
    let pwd = page.locator('input[type="password"]');
    if ((await pwd.count()) === 0 || !(await pwd.first().isVisible())) {
      const entry = page.locator('a, button').filter({ hasText: LOGIN_TEXT }).first();
      if ((await entry.count()) === 0) return false;
      await entry.click({ timeout: 3000 });
      await page.waitForLoadState('domcontentloaded', { timeout: 8000 });
      pwd = page.locator('input[type="password"]');
    }
    if ((await pwd.count()) === 0) return false;
    const user = page.locator(
      'input[type="text"], input[type="email"], input[type="tel"], '
      + 'input[name*="user" i], input[name*="account" i], input[name*="phone" i]').first();
    if (await user.count()) {
      await user.fill(username, { timeout: 3000 });
    }
    await pwd.first().fill(password, { timeout: 3000 });
    let submit = page.locator('button[type="submit"], input[type="submit"]').first();
    if ((await submit.count()) === 0) {
      submit = page.locator('button, [role="button"]').filter({ hasText: LOGIN_TEXT }).first();
    }
    if ((await submit.count()) === 0) return false;
    await submit.click({ timeout: 3000 });
    await page.waitForLoadState('domcontentloaded', { timeout: 8000 });
    await page.waitForTimeout(600);
    const left = page.locator('input[type="password"]');
    return (await left.count()) === 0 || !(await left.first().isVisible());
  } catch {
    return false;
  }
}

async function settle(page: Page): Promise<void> {
  // 先等主文档就绪（点击可能触发了慢导航，不能只等 networkidle 短超时就走）
  try {
    await page.waitForLoadState('domcontentloaded', { timeout: 10000 });
  } catch { /* 超时不终止 */ }
  try {
    await page.waitForLoadState('networkidle', { timeout: 2000 });
  } catch { /* 超时不终止 */ }
  await page.waitForTimeout(450);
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

async function viewSignature(page: Page, payload: Payload): Promise<string> {
  /** 视图签名：规范化网址 + 正文摘要 + 元素名集合，区分同址不同状态（页签切换）。 */
  let text = '';
  try {
    text = await page.evaluate(
      "() => (document.body ? document.body.innerText : '').replace(/\\s+/g, ' ').slice(0, 4000)");
  } catch {
    text = '';
  }
  const names = (payload.elements || []).map((e) => e?.name ?? '').sort().join('|');
  const digest = crypto.createHash('sha256').update(text + '||' + names, 'utf8').digest('hex').slice(0, 16);
  return `${norm(page.url())}#${digest}`;
}

async function gotoResilient(page: Page, url: string): Promise<void> {
  /** 导航；若被上一个点击未完成的导航打断，等它落地后重试一次。 */
  try {
    await page.goto(url, { waitUntil: 'domcontentloaded', timeout: 20000 });
  } catch (exc) {
    if (!errText(exc).includes('interrupted by another navigation')) throw exc;
    try {
      await page.waitForLoadState('domcontentloaded', { timeout: 15000 });
    } catch { /* 等不到也继续重试导航 */ }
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
  /** 先按选择器点，失败再按 DOM 路径点。
   * 注意：点中慢链接时 Playwright 的 click 会因导航未完成而报超时，但点击其实已生效，
   * 这种情况下若网址已变化也算成功，不能误判为回放失败。 */
  const before = page.url();
  const sel = cand.selector || '';
  if (sel) {
    try {
      await page.locator(sel).first().click({ timeout: 2500 });
      return true;
    } catch { /* 选择器点击失败，走 DOM 路径兜底 */ }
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
    } catch { /* DOM 路径点击失败，走网址变化兜底判定 */ }
  }
  await page.waitForTimeout(300);
  return page.url() !== before;
}

interface QueueItem {
  url: string;
  path: Candidate[];
  name: string;
}

async function main(): Promise<void> {
  const cfg = JSON.parse(fs.readFileSync(process.argv[2], 'utf8'));
  const startUrl: string = cfg.start_url;
  const baseOrigin = originOf(startUrl);
  const maxPages = Number(cfg.max_pages ?? 30);
  const maxDepth = Number(cfg.max_depth ?? 3);
  const extractJs: string = typeof cfg.extract_js_source === 'string'
    ? cfg.extract_js_source : fs.readFileSync(cfg.extract_js, 'utf8');
  const clickablesJs: string = typeof cfg.clickables_js_source === 'string'
    ? cfg.clickables_js_source : fs.readFileSync(cfg.clickables_js, 'utf8');
  let loginDone = false;
  const errors: string[] = [];
  const visitedViews = new Set<string>();
  const triedClicks = new Set<string>();
  const queuedKeys = new Set<string>();
  let emitted = 0;
  const browser = await chromium.launch();
  try {
    const context = await browser.newContext({ viewport: { width: 1280, height: 800 } });
    const page = await context.newPage();
    page.on('dialog', (d) => { d.dismiss().catch(() => undefined); });
    try {
      await page.goto(startUrl, { waitUntil: 'domcontentloaded', timeout: 12000 });
    } catch (exc) { // 落地页超时不终止整次抓取，后面还会正式访问
      errors.push(`${startUrl}: ${errText(exc).slice(0, 120)}`);
    }
    if (cfg.username) {
      emit({ __stage__: '正在尝试自动登录…' });
      loginDone = await tryLogin(page, String(cfg.username), String(cfg.password ?? ''));
      emit({ __stage__: loginDone ? '自动登录成功，开始逐页抓取'
                                   : '未检测到登录页或登录未成功，继续按未登录状态抓取' });
    }
    let landingUrl = page.url() || startUrl;
    if (landingUrl === 'about:blank' || !sameOrigin(originOf(landingUrl), baseOrigin)) {
      landingUrl = startUrl; // 导航未真正落地（如超时）时回到起始地址正式访问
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
    // 队列项：{url: 回放起点网址, path: 点击路径, name: 视图面包屑名}
    const queue: QueueItem[] = [{ url: landingUrl, path: [], name: landingName }];
    queuedKeys.add(`${landingUrl}|[]`);
    let steps = 0;
    const maxSteps = maxPages * 8;
    while (queue.length && emitted < maxPages && steps < maxSteps) {
      const item = queue.shift() as QueueItem;
      steps += 1;
      // 先报正在访问哪个视图（长加载时用户也能立刻看到目标），再真正导航
      emit({ __visiting__: item.url, __view__: item.name });
      try {
        await gotoResilient(page, item.url);
        await settle(page);
        let replayOk = true;
        for (const cand of item.path) {
          const href = cand.href || '';
          let navigated = false;
          if (cand.tag === 'a' && href && !href.startsWith('#') && !href.startsWith('javascript:')) {
            const target = new URL(href, page.url()).toString();
            if (sameOrigin(originOf(target), baseOrigin)) {
              await gotoResilient(page, target); // 真链接直接导航，比模拟点击稳
              navigated = true;
            }
          }
          if (!navigated && !(await clickCandidate(page, cand))) {
            replayOk = false;
            break;
          }
          await settle(page);
        }
        if (!replayOk) continue;
      } catch (exc) {
        errors.push(`${item.url}: ${errText(exc).slice(0, 120)}`);
        continue;
      }
      if (!sameOrigin(originOf(page.url()), baseOrigin)) {
        continue; // 点出站外了，丢弃该视图
      }
      for (const other of [...context.pages()]) { // 关掉点击新开的标签页
        if (other !== page) {
          try {
            await other.close();
          } catch { /* 已关闭的标签页忽略 */ }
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
      if (visitedViews.has(signature)) continue;
      visitedViews.add(signature);
      // 先发一张视图截图（带视口尺寸），编排层会把它挂到随后入库的这个视图上，
      // 平台里就能在截图上按编号标记元素、点标记定位元素。
      try {
        const shot = await page.screenshot({ type: 'jpeg', quality: 62 });
        emit({ __shot__: true, vp: [1280, 800], image: shot.toString('base64') });
      } catch { /* 截图失败不影响元素入库 */ }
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
        if (href) {
          if (SKIP_PATH.test(pathOf(href))) continue;
          const lowerPath = pathOf(href).toLowerCase();
          if (SKIP_EXT.some((ext) => lowerPath.endsWith(ext))) continue;
          if (href.startsWith('http') && !sameOrigin(originOf(href), baseOrigin)) continue;
        }
        const clickKey = `${signature}|${cand.selector || ''}|${text}`;
        if (triedClicks.has(clickKey)) continue;
        triedClicks.add(clickKey);
        const label = text || (href ? pathOf(href).split('/').pop() as string
                                    : (cand.tag ?? '元素'));
        const child: QueueItem = {
          url: item.url,
          path: [...item.path, cand],
          name: `${item.name} › ${label}`.slice(0, 200),
        };
        const qkey = `${child.url}|${JSON.stringify(child.path)}`;
        if (queuedKeys.has(qkey)) continue;
        queuedKeys.add(qkey);
        queue.push(child);
      }
    }
  } finally {
    await browser.close();
  }
  emit({ __summary__: { pages: emitted, login_performed: loginDone, errors: errors.slice(0, 8) } });
}

main().catch((exc) => { // 输出一行可读错误给编排层展示，不甩整段堆栈
  const msg = errText(exc);
  const firstLine = msg ? msg.split('\n')[0] : (exc as Error)?.name || 'Error';
  console.log(JSON.stringify({ error: firstLine.slice(0, 300) }));
});
