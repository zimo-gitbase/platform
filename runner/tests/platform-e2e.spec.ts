/**
 * 真实项目站点端到端验收测试（直连 http://localhost:5173）：
 * 验证：自动启动真实 Chromium -> 打开当前平台登录页 -> 精准定位输入账号密码登录
 * -> 断言工作台正常加载 -> 退出自动清理无残留进程。
 */
import { test, expect } from '@playwright/test';
import { browserManager, findChromiumPidsBySession, smartPage } from '../dist/browser';

const PLATFORM_URL = process.env.PLATFORM_URL || 'http://localhost:5173';
const USERNAME = process.env.PLATFORM_USER || 'admin';
const PASSWORD = process.env.PLATFORM_PASSWORD || 'admin123';

test('真实平台站点端到端：登录 -> 工作台渲染 -> 浏览器自动清理', async () => {
  // 先探测本地站点是否可达（CI 未起平台前后端时跳过，避免误阻断独立 runner CI）
  let reachable = false;
  try {
    const resp = await fetch(PLATFORM_URL);
    reachable = resp.ok;
  } catch {
    reachable = false;
  }
  test.skip(!reachable, `未检测到运行中的平台站点 ${PLATFORM_URL}，跳过真实站点 E2E`);

  const managed = await browserManager.launch();
  const { sessionId, sessionDir } = managed;
  const ctx = await managed.newContext();
  const page = await ctx.newPage();
  const sp = smartPage(page, 10_000);

  try {
    await page.goto(`${PLATFORM_URL}/login`, { waitUntil: 'domcontentloaded' });

    // 精准定位：仅命中唯一输入框与登录按钮
    await sp.fill('input[autocomplete="username"]', USERNAME);
    await sp.fill('input[autocomplete="current-password"]', PASSWORD);
    await sp.click('button.submit');

    // 自动等待跳转到工作台（URL 离开 /login）
    await expect(page).not.toHaveURL(/\/login$/, { timeout: 10_000 });
    await sp.expectVisible('body');

    const title = await page.title();
    expect(title).toContain('全自动智能测试平台');

    // 验证已拿到真实会话 Token
    const token = await page.evaluate(() => localStorage.getItem('platform_token') || '');
    expect(token.length).toBeGreaterThan(10);
  } finally {
    await ctx.close();
    await managed.close();
  }

  expect(findChromiumPidsBySession(sessionId)).toEqual([]);
  const fs = await import('fs');
  expect(fs.existsSync(sessionDir)).toBe(false);
});
