/**
 * 6 大核心业务不变量 + 真实 Chromium 能力全套自动化测试
 *
 * 所有浏览器实例均通过统一生命周期管理器 browserManager 启动与回收；
 * 所有元素定位均通过 SmartPage 执行（零 sleep / 零 .first() 静默取值）。
 */
import * as fs from 'fs';
import * as os from 'os';
import * as path from 'path';
import { test, expect } from '@playwright/test';
import {
  AmbiguousElementError,
  ElementNotFoundError,
  browserManager,
  findChromiumPidsBySession,
  resolveHeadlessMode,
  smartPage,
} from '../dist/browser';
import { startArenaServer, type ArenaHandle } from './fixtures/arena-server';

let arena: ArenaHandle;

test.beforeAll(async () => {
  arena = await startArenaServer();
});

test.afterAll(async () => {
  await browserManager.disposeAll();
  if (arena) await arena.close();
});

test('真实 Chromium 内核一致性与无痕化进程回收（不变量 1）', async () => {
  const managed = await browserManager.launch();
  const { sessionId, sessionDir } = managed;
  expect(fs.existsSync(sessionDir)).toBe(true);
  // 运行期间 OS 进程表中必须真实存在带会话标记的 Chromium 进程
  expect(findChromiumPidsBySession(sessionId).length).toBeGreaterThan(0);

  const ctx = await managed.newContext();
  const page = await ctx.newPage();
  await page.goto(arena.mainUrl);

  const env = await page.evaluate(() => ({
    ua: navigator.userAgent,
    hasShadowDom: typeof HTMLElement.prototype.attachShadow === 'function',
    hasWebGL: !!document.createElement('canvas').getContext('webgl2') || !!document.createElement('canvas').getContext('webgl'),
    v8Check: typeof BigInt === 'function' && typeof Promise.allSettled === 'function',
  }));

  expect(env.ua).toContain('Chrome/');
  expect(env.ua).not.toContain('HeadlessChrome');
  expect(env.hasShadowDom).toBe(true);
  expect(env.v8Check).toBe(true);

  await ctx.close();
  await managed.close();

  // 关闭后零残留进程 + 零残留临时目录
  expect(findChromiumPidsBySession(sessionId)).toEqual([]);
  expect(fs.existsSync(sessionDir)).toBe(false);
});

test('元素唯一性不变量：0 命中与多命中均立即给出带候选诊断的强报错（不变量 2）', async () => {
  await browserManager.withPage(async ({ page }) => {
    const sp = smartPage(page, 1200);
    await page.goto(arena.mainUrl);

    // 1) 多策略精确命中 1 个元素：label / placeholder / xpath / role / testid
    await sp.fill({ strategy: 'label', value: '订单编号' }, 'ORD-9527');
    await sp.click({ strategy: 'role', value: 'button', name: '确认下单', exact: true });
    await sp.expectText('xpath=//span[@data-testid="order-status"]', '已提交:ORD-9527');

    // 2) 命中多个（2 个 .dup-btn）-> 必须抛出 AmbiguousElementError，严禁静默取第一个
    let ambigErr: unknown = null;
    try {
      await sp.click('.dup-btn', { timeout: 1500 });
    } catch (e) {
      ambigErr = e;
    }
    expect(ambigErr).toBeInstanceOf(AmbiguousElementError);
    const ae = ambigErr as AmbiguousElementError;
    expect(ae.matchCount).toBe(2);
    expect(ae.matches.length).toBe(2);
    expect(ae.message).toContain('dup-1');
    expect(ae.message).toContain('dup-2');

    // 3) 命中 0 个 -> 必须抛出 ElementNotFoundError 且附带可见候选元素摘要
    let notFoundErr: unknown = null;
    try {
      await sp.click('[data-testid="never-exists-xyz"]', { timeout: 600 });
    } catch (e) {
      notFoundErr = e;
    }
    expect(notFoundErr).toBeInstanceOf(ElementNotFoundError);
    const nfe = notFoundErr as ElementNotFoundError;
    expect(nfe.candidates.length).toBeGreaterThan(0);
    expect(nfe.message).toContain('never-exists-xyz');
  });
});

test('穿透式选择器引擎：2 层嵌套 Open Shadow DOM + 真跨源 OOPIF iframe', async () => {
  await browserManager.withPage(async ({ page }) => {
    const sp = smartPage(page, 5000);
    await page.goto(arena.mainUrl);

    // 穿透两层 Open Shadow DOM 定位并交互
    await sp.fill('testid=deep-shadow-input', 'SHADOW_OK');
    await sp.click({ strategy: 'role', value: 'button', name: '穿透点击', exact: true });
    await sp.expectText('[data-testid="deep-shadow-out"]', 'Shadow收到:SHADOW_OK');

    // 跨越不同端口（真实跨源 OOPIF）定位 iframe 内元素并交互
    await sp.fill({ strategy: 'testid', value: 'frame-input', frames: ['#cross-origin-frame'] }, 'IFRAME_OK');
    await sp.click({
      strategy: 'role',
      value: 'button',
      name: '提交子表单',
      exact: true,
      frames: ['#cross-origin-frame'],
    });
    await sp.expectText(
      { strategy: 'css', value: '#frame-result', frames: ['#cross-origin-frame'] },
      '跨源已收到:IFRAME_OK',
    );
  });
});

test('动态内容不变量：延迟挂载 + 销毁重建元素无需 sleep 稳定点击，永不出现则超时报错（不变量 3）', async () => {
  await browserManager.withPage(async ({ page }) => {
    const sp = smartPage(page, 4000);
    await page.goto(arena.mainUrl);

    // 延迟 320ms 才挂载的按钮：零 sleep 自动等待可见并点击
    await sp.click('testid=delayed-btn');
    await sp.expectText('testid=dynamic-result', '延迟按钮已点击');

    // 重新进入页面验证「先挂载 disabled 旧节点 -> 销毁 -> 重建可点击新节点」
    await page.goto(arena.mainUrl);
    await sp.click({ strategy: 'testid', value: 'remount-btn' });
    await sp.expectText('testid=dynamic-result', '重建节点已点击');

    // 永不出现的元素：在超时窗口结束后明确抛错，不提前失败也不永久阻塞
    const t0 = Date.now();
    await expect(sp.locateUnique('testid=will-never-mount', { timeout: 500 })).rejects.toThrow(ElementNotFoundError);
    const elapsed = Date.now() - t0;
    expect(elapsed).toBeGreaterThanOrEqual(450);
    expect(elapsed).toBeLessThan(3500);
  });
});

test('Browser Context 隔离不变量：用例 A 写入 cookie/storage 绝不污染用例 B（不变量 4）', async () => {
  const managed = await browserManager.launch();
  try {
    // Context A 写入 cookie / localStorage / sessionStorage
    const ctxA = await managed.newContext();
    const pageA = await ctxA.newPage();
    await pageA.goto(`${arena.mainUrl}/storage`);
    await pageA.evaluate(() => (window as unknown as { __writeState: (v: string) => void }).__writeState('from_A'));
    const stateA = JSON.parse(await smartPage(pageA).getText('testid=storage-state'));
    expect(stateA.cookie).toContain('iso_key=from_A');
    expect(stateA.local).toBe('from_A');
    expect(stateA.session).toBe('from_A');

    // Context B 独立打开同页面读取同名 key，必须完全干净
    const ctxB = await managed.newContext();
    const pageB = await ctxB.newPage();
    await pageB.goto(`${arena.mainUrl}/storage`);
    const stateB = JSON.parse(await smartPage(pageB).getText('testid=storage-state'));
    expect(stateB.cookie).not.toContain('from_A');
    expect(stateB.local).toBeNull();
    expect(stateB.session).toBeNull();

    // Context B 写入 from_B 后再次回读 Context A，确认双向零污染
    await pageB.evaluate(() => (window as unknown as { __writeState: (v: string) => void }).__writeState('from_B'));
    await pageA.reload();
    const stateAAgain = JSON.parse(await smartPage(pageA).getText('testid=storage-state'));
    expect(stateAAgain.local).toBe('from_A');
    expect(stateAAgain.cookie).toContain('iso_key=from_A');

    await ctxA.close();
    await ctxB.close();
  } finally {
    await managed.close();
  }
});

test('网络拦截打桩 vs 直连真实站点双模式', async () => {
  const managed = await browserManager.launch();
  try {
    // 1) 打桩模式：拦截 /api/data 返回确定性 mock
    const mockedCtx = await managed.newContext({
      routeMocks: [
        {
          url: '**/api/data',
          handler: async (route) => {
            await route.fulfill({
              status: 200,
              contentType: 'application/json',
              body: JSON.stringify({ source: 'mock-stub', value: 'STUBBED_999' }),
            });
          },
        },
      ],
    });
    const p1 = await mockedCtx.newPage();
    const sp1 = smartPage(p1);
    await p1.goto(arena.mainUrl);
    await sp1.click('testid=fetch-data-btn');
    await sp1.expectText('testid=api-result', 'mock-stub:STUBBED_999');
    await mockedCtx.close();

    // 2) 直连真实站点模式：不拦截，校验真实响应
    const liveCtx = await managed.newContext();
    const p2 = await liveCtx.newPage();
    const sp2 = smartPage(p2);
    await p2.goto(arena.mainUrl);
    await sp2.click('testid=fetch-data-btn');
    await sp2.expectText('testid=api-result', 'live-backend:REAL_DATA_2026');
    await liveCtx.close();
  } finally {
    await managed.close();
  }
});

test('无痕默认态与可选 storageState 登录态持久化复用', async () => {
  const stateFile = path.join(os.tmpdir(), `arena-state-${process.pid}-${Date.now()}.json`);
  const managed = await browserManager.launch();
  try {
    // 1) 登录并导出 storageState
    const loginCtx = await managed.newContext();
    const loginPage = await loginCtx.newPage();
    const spLogin = smartPage(loginPage);
    await loginPage.goto(`${arena.mainUrl}/login`);
    await spLogin.fill('testid=login-user', 'architect');
    await spLogin.click('testid=login-btn');
    await spLogin.expectText('testid=auth-status', 'WELCOME:architect');
    await loginCtx.saveStorageState(stateFile);
    await loginCtx.close();

    // 2) 默认无痕 Context 访问受保护页 -> 必为未登录
    const incognitoCtx = await managed.newContext();
    const pIncognito = await incognitoCtx.newPage();
    await pIncognito.goto(`${arena.mainUrl}/dashboard`);
    await smartPage(pIncognito).expectText('testid=auth-status', 'UNAUTHORIZED');
    await incognitoCtx.close();

    // 3) 加载 storageState 复用的 Context -> 免登录直达受保护页
    const reusedCtx = await managed.newContext({ storageStatePath: stateFile });
    const pReused = await reusedCtx.newPage();
    await pReused.goto(`${arena.mainUrl}/dashboard`);
    const spReused = smartPage(pReused);
    await spReused.expectText('testid=auth-status', 'WELCOME:architect');
    await spReused.expectText('testid=ls-user', 'architect');
    await reusedCtx.close();
  } finally {
    await managed.close();
    fs.rmSync(stateFile, { force: true });
  }
});

test('环境自适应不变量：CI 自动无头与本地有头切换行为一致（不变量 6）', async () => {
  const prevCI = process.env.CI;
  const prevHeaded = process.env.TEST_HEADED;
  try {
    process.env.CI = 'true';
    process.env.TEST_HEADED = '1';
    expect(resolveHeadlessMode()).toBe(true); // CI 强制无头

    delete process.env.CI;
    process.env.TEST_HEADED = '1';
    expect(resolveHeadlessMode()).toBe(false); // 本地有头可调试

    delete process.env.TEST_HEADED;
    expect(resolveHeadlessMode()).toBe(true);
  } finally {
    if (prevCI === undefined) delete process.env.CI;
    else process.env.CI = prevCI;
    if (prevHeaded === undefined) delete process.env.TEST_HEADED;
    else process.env.TEST_HEADED = prevHeaded;
  }

  // 在当前环境（本地未设置 CI 时可实测有头+无头双模式）执行同一套定位断言验证一致性
  const modes = process.env.CI ? [true] : [true, false];
  for (const headless of modes) {
    await browserManager.withPage(
      async ({ page }) => {
        const sp = smartPage(page);
        await page.goto(arena.mainUrl);
        await sp.fill('testid=deep-shadow-input', `MODE_${headless ? 'HEADLESS' : 'HEADED'}`);
        await sp.click('testid=deep-shadow-btn');
        await sp.expectText('testid=deep-shadow-out', `Shadow收到:MODE_${headless ? 'HEADLESS' : 'HEADED'}`);
      },
      { launch: { headless }, label: headless ? 'mode-headless' : 'mode-headed' },
    );
  }
});
