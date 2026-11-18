/**
 * 代码生成模板：逐字移植 Django apps/codegen/services.py 的 6 个生成函数。
 * 模板字符串（注释、断言文案、空行）与 Python 端拼接结果保持一致，不要随意改动。
 */
import { caseSlug, pyJsonDumps, pyRepr } from './text-utils';

function traceOf(caseCode: string, requirementCode: string): string {
  return `需求: ${requirementCode || '未关联'} | 用例: ${caseCode}`;
}

export function generateApiTestCode(opts: {
  caseCode: string; title: string; method: string; path: string;
  expectedStatus?: number; requirementCode?: string;
}): string {
  const expectedStatus = opts.expectedStatus ?? 200;
  const trace = traceOf(opts.caseCode, opts.requirementCode ?? '');
  const func = 'test_' + caseSlug(opts.caseCode);
  return (
    '"""' + opts.title + '\n追溯: ' + trace + '\n由平台一键生成，可在页面编辑，每次保存生成新版本。"""\n' +
    'import logging\nimport requests\n\nlogger = logging.getLogger(__name__)\n\n\n' +
    `def ${func}(base_url: str) -> None:\n` +
    `    response = requests.request("${opts.method.toUpperCase()}", f"{base_url}${opts.path}", timeout=10)\n` +
    "    logger.info('status=%s', response.status_code)\n" +
    `    assert response.status_code == ${expectedStatus}\n`
  );
}

export function generateApiTsCode(opts: {
  caseCode: string; title: string; method: string; path: string;
  expectedStatus?: number; requirementCode?: string;
  responseFields?: Record<string, any> | null;
  expectValues?: Record<string, any> | null;
}): string {
  const expectedStatus = opts.expectedStatus ?? 200;
  const trace = traceOf(opts.caseCode, opts.requirementCode ?? '');
  const testName = JSON.stringify(`${opts.caseCode} ${opts.title}`);
  const urlPath = opts.path.replace(/\{[^}]+\}/g, '1');
  const placeholderNote = urlPath !== opts.path
    ? '  // 注：路径参数 {..} 已用 1 占位，按被测数据在代码中调整\n' : '';
  const typeMap: Record<string, string> = {
    string: 'string', integer: 'number', number: 'number', boolean: 'boolean',
  };
  let layer2 = '';
  for (const [key, ftype] of Object.entries(opts.responseFields ?? {})) {
    const k = JSON.stringify(key);
    layer2 += `  expect(body, '响应缺少契约字段 ${key}').toHaveProperty(${k});\n`;
    if (Object.prototype.hasOwnProperty.call(typeMap, ftype)) {
      layer2 += `  expect(typeof body[${k}], '字段 ${key} 类型应为 ${ftype}').toBe('${typeMap[ftype as string]}');\n`;
    } else if (ftype === 'array') {
      layer2 += `  expect(Array.isArray(body[${k}]), '字段 ${key} 应为数组').toBe(true);\n`;
    } else if (ftype === 'object') {
      layer2 += `  expect(typeof body[${k}], '字段 ${key} 应为对象').toBe('object');\n`;
    }
  }
  let layer3 = '';
  for (const [key, val] of Object.entries(opts.expectValues ?? {})) {
    layer3 += `  expect(body[${JSON.stringify(key)}], '字段 ${key} 期望值不符').toEqual(${pyJsonDumps(val)});\n`;
  }
  return (
    '/**\n * ' + opts.title + '\n * 追溯: ' + trace + '\n' +
    ' * 由平台一键生成：Playwright Test 接口用例（三层断言：状态/结构/语义）。\n */\n' +
    "import { test, expect } from '@playwright/test';\n\n" +
    "const BASE_URL = process.env.BASE_URL ?? '';\n\n" +
    `test(${testName}, async ({ request }) => {\n` +
    placeholderNote +
    `  const resp = await request.fetch(BASE_URL + ${JSON.stringify(urlPath)}, { method: ${JSON.stringify(opts.method.toUpperCase())} });\n` +
    '  // 第一层 · 状态\n' +
    `  expect(resp.status(), '状态码不符').toBe(${Math.trunc(expectedStatus)});\n` +
    '  // 第二层 · 结构（响应须为合法 JSON，契约字段须存在且类型正确）\n' +
    '  const text = await resp.text();\n' +
    '  let body: any = null;\n' +
    '  try { body = JSON.parse(text); } catch { body = null; }\n' +
    "  expect(body, '响应应为合法 JSON').not.toBeNull();\n" +
    layer2 +
    (layer3 ? '  // 第三层 · 语义（关键字段期望值）\n' + layer3 : '') +
    '});\n'
  );
}

export function generateUiPoCode(opts: { pageName: string; elements: Array<Record<string, any>> }): string {
  let out = `"""页面对象: ${opts.pageName}（PO 模式，由元素库生成）"""\nfrom __future__ import annotations\n\n\nclass ${opts.pageName}Page:\n    def __init__(self, page):\n        self.page = page\n`;
  for (const el of opts.elements) {
    out += `        self.${el.name} = page.locator(${pyRepr(String(el.locator))})\n`;
  }
  return out;
}

/** 元素 -> Playwright TS 定位表达式，语义优先（与 Python _ts_locator_expr 一致）。 */
export function tsLocatorExpr(el: Record<string, any>): string {
  const candidates: Array<Record<string, any>> = el.locators || [];
  const byStrategy = new Map<string, string>();
  for (const cand of candidates) {
    const strategy = cand?.strategy ?? '';
    if (!byStrategy.has(strategy)) byStrategy.set(strategy, cand?.value ?? '');
  }
  const attrValue = (raw: string, attr: string): string => {
    const m = new RegExp(attr + '="([^"]+)"').exec(raw || '');
    return m ? m[1] : '';
  };
  if (byStrategy.get('data-testid')) {
    const raw = byStrategy.get('data-testid') as string;
    const tid = attrValue(raw, 'data-testid') || raw;
    return `page.getByTestId(${JSON.stringify(tid)})`;
  }
  if (byStrategy.get('aria-label')) {
    const raw = byStrategy.get('aria-label') as string;
    const label = attrValue(raw, 'aria-label') || raw;
    return `page.getByLabel(${JSON.stringify(label)})`;
  }
  if (byStrategy.get('text')) {
    return `page.getByText(${JSON.stringify(byStrategy.get('text'))})`;
  }
  const semantic = String(el.semantic ?? '').trim();
  if (semantic && [...semantic].length <= 40) {
    return `page.getByText(${JSON.stringify(semantic)})`;
  }
  return `page.locator(${JSON.stringify(el.locator ?? '')})`;
}

export function generateUiTsCode(opts: {
  caseCode: string; title: string; pageName: string;
  elements: Array<Record<string, any>>; requirementCode?: string;
}): string {
  const trace = traceOf(opts.caseCode, opts.requirementCode ?? '');
  const testName = JSON.stringify(`${opts.caseCode} ${opts.title}`);
  let checks = '';
  for (const el of opts.elements) {
    checks += `  await expect(${tsLocatorExpr(el)}).toBeVisible();\n`;
  }
  return (
    '/**\n * ' + opts.title + '\n * 追溯: ' + trace + '\n' +
    ' * 由平台一键生成：Playwright Test（TypeScript），语义定位优先。\n */\n' +
    "import { test, expect } from '@playwright/test';\n\n" +
    "const BASE_URL = process.env.BASE_URL ?? '';\n\n" +
    `test(${testName}, async ({ page }) => {\n` +
    '  await page.goto(BASE_URL, { timeout: 15000 });\n' +
    "  await expect(page.locator('body')).toBeVisible();\n" +
    checks +
    '});\n'
  );
}

export function generateUiTestCode(opts: {
  caseCode: string; title: string; pageName: string;
  elements: Array<Record<string, any>>; requirementCode?: string;
}): string {
  const po = generateUiPoCode({ pageName: opts.pageName, elements: opts.elements })
    .split('from __future__ import annotations\n').join('');
  const func = 'test_' + caseSlug(opts.caseCode);
  const trace = traceOf(opts.caseCode, opts.requirementCode ?? '');
  let checks = '';
  for (const el of opts.elements) {
    checks += `        assert page.locator(${pyRepr(String(el.locator))}).count() >= 0\n`;
  }
  return (
    '"""' + opts.title + '\n追溯: ' + trace + '\n由平台一键生成：PO + Playwright 测试。"""\n' +
    'from __future__ import annotations\nimport pytest\n\n' +
    "playwright_sync = pytest.importorskip('playwright.sync_api', reason='未安装 playwright，属环境问题')\n\n\n" +
    po +
    `\n\ndef ${func}(base_url: str) -> None:\n` +
    '    with playwright_sync.sync_playwright() as pw:\n' +
    '        browser = pw.chromium.launch()\n' +
    '        page = browser.new_page()\n' +
    '        page.goto(base_url, timeout=15000)\n' +
    '        assert page.title() is not None\n' +
    checks +
    '        browser.close()\n'
  );
}

export function generateAppTestCode(opts: {
  caseCode: string; title: string; requirementCode?: string;
}): string {
  const func = 'test_' + caseSlug(opts.caseCode);
  const trace = traceOf(opts.caseCode, opts.requirementCode ?? '');
  return (
    '"""' + opts.title + '\n追溯: ' + trace + '\n由平台一键生成：Appium App 测试骨架。"""\n' +
    'import os\nimport pytest\n\n' +
    "webdriver = pytest.importorskip('appium.webdriver', reason='未安装 appium，属环境问题')\n\n\n" +
    `def ${func}() -> None:\n` +
    "    server = os.environ.get('APPIUM_SERVER', 'http://127.0.0.1:4723')\n" +
    "    caps = {'platformName': os.environ.get('APP_PLATFORM', 'Android'),\n" +
    "            'appPackage': os.environ.get('APP_PACKAGE', ''),\n" +
    "            'appActivity': os.environ.get('APP_ACTIVITY', '')}\n" +
    '    driver = webdriver.Remote(server, options=None)\n' +
    '    try:\n' +
    '        assert driver.session_id\n' +
    '    finally:\n' +
    '        driver.quit()\n'
  );
}
