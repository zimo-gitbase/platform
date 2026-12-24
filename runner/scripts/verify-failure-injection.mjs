#!/usr/bin/env node
/**
 * 真实失败注入验证：
 * 故意构造两类真实失败（1. 选择器失效；2. 站点业务断言失败），验证：
 * - 报错信息能明确区分「选择器问题 ([ElementNotFound])」与「站点断言失败 ([AssertionError])」；
 * - 失败时自动落盘非空 trace.zip（合法 ZIP 魔数 PK）、失败截图 failure.png（合法 PNG 头）、失败视频 failure.webm；
 * - 失败后依然零残留 Chromium 进程。
 */
import * as fs from 'fs';
import * as os from 'os';
import * as path from 'path';
import { fileURLToPath } from 'url';
import { createRequire } from 'module';

const require = createRequire(import.meta.url);
const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const {
  ElementNotFoundError,
  browserManager,
  findChromiumPidsBySession,
  smartPage,
} = require(path.join(ROOT, 'dist', 'browser', 'index.js'));

import * as http from 'http';

function startSimpleSite() {
  return new Promise((resolve) => {
    const server = http.createServer((_req, res) => {
      res.writeHead(200, { 'Content-Type': 'text/html; charset=utf-8' });
      res.end(`<!doctype html><html><body>
        <h1 data-testid="price">¥99.00</h1>
        <button data-testid="buy-btn" type="button">立即购买</button>
      </body></html>`);
    });
    server.listen(0, '127.0.0.1', () => {
      const { port } = server.address();
      resolve({ url: `http://127.0.0.1:${port}`, close: () => new Promise((r) => server.close(r)) });
    });
  });
}

function assertValidArtifacts(label, artifacts) {
  if (!artifacts.tracePath || !fs.existsSync(artifacts.tracePath)) {
    throw new Error(`[${label}] 缺少 trace.zip 产物`);
  }
  const traceBuf = fs.readFileSync(artifacts.tracePath);
  if (traceBuf.length < 100 || traceBuf[0] !== 0x50 || traceBuf[1] !== 0x4b) {
    throw new Error(`[${label}] trace.zip 不是合法 ZIP 文件（size=${traceBuf.length}）`);
  }

  if (!artifacts.screenshotPath || !fs.existsSync(artifacts.screenshotPath)) {
    throw new Error(`[${label}] 缺少失败截图 failure.png`);
  }
  const pngBuf = fs.readFileSync(artifacts.screenshotPath);
  if (pngBuf.length < 100 || pngBuf[0] !== 0x89 || pngBuf[1] !== 0x50) {
    throw new Error(`[${label}] failure.png 不是合法 PNG 文件（size=${pngBuf.length}）`);
  }

  if (!artifacts.videoPath || !fs.existsSync(artifacts.videoPath)) {
    throw new Error(`[${label}] 缺少失败视频 failure.webm`);
  }
  const videoSize = fs.statSync(artifacts.videoPath).size;
  if (videoSize < 100) {
    throw new Error(`[${label}] failure.webm 过小（size=${videoSize}）`);
  }

  console.log(
    `PASS [failure-injection:${label}] trace=${traceBuf.length}B, screenshot=${pngBuf.length}B, video=${videoSize}B`,
  );
}

async function main() {
  const site = await startSimpleSite();
  const artifactsRoot = fs.mkdtempSync(path.join(os.tmpdir(), 'platform-failure-artifacts-'));
  const managed = await browserManager.launch({ headless: true });
  const { sessionId } = managed;

  try {
    // 场景 1：选择器问题注入
    {
      const ctx = await managed.newContext({ trace: true, recordVideo: true, artifactsDir: artifactsRoot });
      const page = await ctx.newPage();
      await page.goto(site.url);
      let caught = null;
      try {
        await smartPage(page, 600).click('[data-testid="drifted-selector-404"]');
      } catch (err) {
        caught = err;
      }
      const artifacts = await ctx.close({ failed: !!caught, label: 'selector-not-found' });
      if (!(caught instanceof ElementNotFoundError)) {
        throw new Error(`期望 ElementNotFoundError，实际: ${caught}`);
      }
      if (!caught.message.includes('buy-btn')) {
        throw new Error(`诊断信息应包含页面可见候选元素 buy-btn，实际:\n${caught.message}`);
      }
      assertValidArtifacts('selector-problem', artifacts);
    }

    // 场景 2：站点真 Bug 断言注入（页面显示 ¥99.00，断言期望 ¥88.00）
    {
      const ctx = await managed.newContext({ trace: true, recordVideo: true, artifactsDir: artifactsRoot });
      const page = await ctx.newPage();
      await page.goto(site.url);
      let caught = null;
      try {
        await smartPage(page, 600).expectText('testid=price', '¥88.00');
      } catch (err) {
        caught = err;
      }
      const artifacts = await ctx.close({ failed: !!caught, label: 'site-bug-assertion' });
      if (!caught || !String(caught.message).includes('[AssertionError]') || !String(caught.message).includes('¥99.00')) {
        throw new Error(`期望明确的站点断言失败诊断，实际: ${caught}`);
      }
      assertValidArtifacts('site-bug', artifacts);
    }
  } finally {
    await managed.close();
    await site.close();
    fs.rmSync(artifactsRoot, { recursive: true, force: true });
  }

  const residuals = findChromiumPidsBySession(sessionId);
  if (residuals.length > 0) {
    throw new Error(`失败注入后仍有残留 Chromium 进程: ${JSON.stringify(residuals)}`);
  }
  console.log('ALL FAILURE INJECTION CHECKS PASSED (Trace + Screenshot + Video verified, 0 residual processes)');
}

main().catch((err) => {
  console.error('FAIL', err);
  process.exit(1);
});
