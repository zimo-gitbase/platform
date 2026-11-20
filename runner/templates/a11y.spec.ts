/**
 * a11y.spec.ts — 可访问性（axe-core）检查模板
 *
 * 放在 runner/templates 下，作为「可选」spec 模板由平台/手工提交到 runner 执行；
 * 不参与服务端 build（server build 只编译 src/，本模板由 tsconfig.templates.json 做类型检查）。
 *
 * 依赖：@axe-core/playwright（已写进 runner/package.json）。
 * 若运行环境没装该依赖，用例会明确 `test.skip` 并给出原因——不会假通过。
 *
 * 触发方式（详见 docs/cli-pad-a11y.md）：
 *   POST /jobs  {"files": [{"path": "a11y.spec.ts", "content": "<本文件内容>"}],
 *                "env": {"BASE_URL": "http://127.0.0.1:8000", "A11Y_PATHS": "/,/login"}}
 * 或本地：cd runner && BASE_URL=http://127.0.0.1:8000 npx playwright test templates/a11y.spec.ts
 *
 * 证据：
 * - 结果 JSON 以附件 a11y-violations 写进 Playwright 报告（trace/report 可见）；
 * - 设置 A11Y_EVIDENCE_PATH=/abs/path.json 时额外落盘一份；
 * - 标准输出打印 `[a11y] <url> violations=<n>`，runner 的 output 里可直接看到。
 *
 * 环境变量：
 *   BASE_URL                被测站点根地址（默认 http://127.0.0.1:8000）
 *   A11Y_PATHS              逗号分隔的页面路径（默认 /）
 *   A11Y_TAGS               axe 规则标签（默认 wcag2a,wcag2aa,wcag21a,wcag21aa）
 *   A11Y_FAIL_ON_VIOLATIONS 1=有 violations 即失败（默认）；0=只出证据不判失败
 *   A11Y_MAX_NODES          每个 violation 明细里保留的节点数（默认 5）
 *   A11Y_EVIDENCE_PATH      证据 JSON 落盘路径（可选）
 */
import * as fs from 'fs';
import * as path from 'path';
import { test, expect, type Page } from '@playwright/test';

interface AxeNode {
  target?: string[];
  html?: string;
  failureSummary?: string;
}

interface AxeViolation {
  id: string;
  impact?: string | null;
  help?: string;
  description?: string;
  nodes?: AxeNode[];
}

interface AxeResultsLike {
  violations: AxeViolation[];
  url?: string;
}

interface AxeBuilderLike {
  withTags(tags: string[]): AxeBuilderLike;
  disableRules(rules: string[]): AxeBuilderLike;
  analyze(): Promise<AxeResultsLike>;
}

type AxeBuilderCtor = new (opts: { page: Page }) => AxeBuilderLike;

const BASE_URL = process.env.BASE_URL || 'http://127.0.0.1:8000';
const PATHS = splitList(process.env.A11Y_PATHS || '/');
const TAGS = splitList(process.env.A11Y_TAGS || 'wcag2a,wcag2aa,wcag21a,wcag21aa');
const FAIL_ON_VIOLATIONS = (process.env.A11Y_FAIL_ON_VIOLATIONS || '1') !== '0';
const MAX_NODES = Math.max(0, Number(process.env.A11Y_MAX_NODES || 5));

function splitList(raw: string): string[] {
  return raw.split(',').map((s) => s.trim()).filter(Boolean);
}

/** 依赖可选：装了就返回构造器，没装返回 null（调用方 skip，不假通过）。 */
async function loadAxeBuilder(): Promise<AxeBuilderCtor | null> {
  try {
    const mod = (await import('@axe-core/playwright')) as unknown as {
      default?: AxeBuilderCtor;
      AxeBuilder?: AxeBuilderCtor;
    };
    return mod.default || mod.AxeBuilder || null;
  } catch {
    return null;
  }
}

function resolveUrl(target: string): string {
  if (target.startsWith('http://') || target.startsWith('https://')) return target;
  let root = BASE_URL;
  while (root.endsWith('/')) root = root.slice(0, -1);
  return root + (target.startsWith('/') ? target : '/' + target);
}

function summarize(violations: AxeViolation[]): unknown[] {
  return violations.map((v) => ({
    id: v.id,
    impact: v.impact || 'unknown',
    help: v.help || '',
    node_count: (v.nodes || []).length,
    nodes: (v.nodes || []).slice(0, MAX_NODES).map((n) => ({
      target: n.target || [],
      html: (n.html || '').slice(0, 300),
      failure_summary: (n.failureSummary || '').slice(0, 500),
    })),
  }));
}

test.describe('可访问性（axe）', () => {
  for (const target of PATHS) {
    test(`axe violations 检查：${target}`, async ({ page }, testInfo) => {
      const AxeBuilder = await loadAxeBuilder();
      if (!AxeBuilder) {
        test.skip(true, '未安装 @axe-core/playwright：跳过 a11y 检查（不是通过）');
        return;
      }
      const url = resolveUrl(target);
      await page.goto(url, { waitUntil: 'load' });
      const results = await new AxeBuilder({ page }).withTags(TAGS).analyze();
      const violations = results.violations || [];
      const payload = {
        url,
        tags: TAGS,
        fail_on_violations: FAIL_ON_VIOLATIONS,
        violation_count: violations.length,
        violations: summarize(violations),
      };
      const body = JSON.stringify(payload, null, 2);
      await testInfo.attach('a11y-violations', { body, contentType: 'application/json' });

      const outPath = process.env.A11Y_EVIDENCE_PATH;
      if (outPath) {
        fs.mkdirSync(path.dirname(outPath), { recursive: true });
        fs.writeFileSync(outPath, body, 'utf8');
      }
      console.log(`[a11y] ${url} violations=${violations.length} tags=${TAGS.join(',')}`);
      for (const v of violations) {
        console.log(`[a11y]   ${v.id} (${v.impact || 'unknown'}) x${(v.nodes || []).length}`);
      }

      if (violations.length > 0 && FAIL_ON_VIOLATIONS) {
        const brief = violations.map((v) => `${v.id}(${v.impact || 'unknown'})`).join(', ');
        expect(violations.map((v) => v.id), `a11y violations on ${url}: ${brief}`).toEqual([]);
      }
    });
  }
});
