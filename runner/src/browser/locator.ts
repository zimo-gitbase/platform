/**
 * 统一高精度元素定位与自动等待封装层
 *
 * 锁定不变量：
 * 1. 元素唯一性不变量：每次定位必须恰好命中 1 个元素；命中 0 个或多个立即抛出携带候选诊断信息的错误，
 *    严禁 .first() / .nth(0) / page.$$()[0] 静默取第一个；
 * 2. 动态内容不变量：通过 Playwright 原生 Actionability + 剩余超时预算内的重建重试机制处理延迟加载
 *    与 DOM 卸载重建，严禁手写 sleep / waitForTimeout；
 * 3. 穿透式选择器引擎：支持 CSS / XPath / ARIA role / Text / TestId / Label / Placeholder，
 *    原生穿透 Open Shadow DOM，并支持多层/跨源 iframe 链式定位。
 */
import type { FrameLocator, Locator, Page } from '@playwright/test';

export type LocatorStrategy = 'css' | 'xpath' | 'role' | 'text' | 'testid' | 'label' | 'placeholder';

export interface StructuredTarget {
  strategy: LocatorStrategy;
  value: string;
  /** strategy='role' 时用于匹配可访问名称。 */
  name?: string | RegExp;
  /** strategy='text' / 'label' / 'placeholder' / 'role' 时是否精确匹配。 */
  exact?: boolean;
  /** 跨 iframe 链：按外到内传入 iframe 选择器（支持嵌套与跨源 OOPIF iframe）。 */
  frames?: string[];
}

export type TargetSelector = string | StructuredTarget;

export interface LocateOptions {
  timeout?: number;
  state?: 'visible' | 'attached';
}

export interface ElementSummary {
  tag: string;
  id: string;
  testId: string;
  role: string;
  ariaLabel: string;
  text: string;
  visible: boolean;
}

export class ElementNotFoundError extends Error {
  readonly selectorDescription: string;
  readonly url: string;
  readonly candidates: ElementSummary[];

  constructor(selectorDescription: string, url: string, timeoutMs: number, candidates: ElementSummary[]) {
    const sample = candidates.length
      ? candidates
          .slice(0, 8)
          .map(
            (c, idx) =>
              `  [${idx + 1}] <${c.tag}${c.id ? `#${c.id}` : ''}${c.testId ? ` data-testid="${c.testId}"` : ''}${c.role ? ` role="${c.role}"` : ''}> text="${c.text}"`,
          )
          .join('\n')
      : '  (当前视图无可见可交互候选元素)';
    super(
      `[ElementNotFound] 选择器未命中任何元素（超时 ${timeoutMs}ms）\n` +
        `选择器: ${selectorDescription}\n` +
        `页面地址: ${url}\n` +
        `页面可见候选元素:\n${sample}`,
    );
    this.name = 'ElementNotFoundError';
    this.selectorDescription = selectorDescription;
    this.url = url;
    this.candidates = candidates;
  }
}

export class AmbiguousElementError extends Error {
  readonly selectorDescription: string;
  readonly url: string;
  readonly matchCount: number;
  readonly matches: ElementSummary[];

  constructor(selectorDescription: string, url: string, matchCount: number, matches: ElementSummary[]) {
    const sample = matches
      .slice(0, 10)
      .map(
        (c, idx) =>
          `  [${idx + 1}] <${c.tag}${c.id ? `#${c.id}` : ''}${c.testId ? ` data-testid="${c.testId}"` : ''}${c.role ? ` role="${c.role}"` : ''}${c.ariaLabel ? ` aria-label="${c.ariaLabel}"` : ''}> text="${c.text}" visible=${c.visible}`,
      )
      .join('\n');
    super(
      `[AmbiguousElement] 选择器命中了 ${matchCount} 个元素（要求严格唯一：恰好 1 个）\n` +
        `选择器: ${selectorDescription}\n` +
        `页面地址: ${url}\n` +
        `命中的候选元素:\n${sample}`,
    );
    this.name = 'AmbiguousElementError';
    this.selectorDescription = selectorDescription;
    this.url = url;
    this.matchCount = matchCount;
    this.matches = matches;
  }
}

function normalizeTarget(target: TargetSelector): StructuredTarget {
  if (typeof target !== 'string') return target;
  const raw = target.trim();
  if (raw.startsWith('xpath=')) {
    return { strategy: 'xpath', value: raw.slice('xpath='.length) };
  }
  if (raw.startsWith('//') || raw.startsWith('(.//') || raw.startsWith('(/')) {
    return { strategy: 'xpath', value: raw };
  }
  if (raw.startsWith('testid=')) {
    return { strategy: 'testid', value: raw.slice('testid='.length) };
  }
  if (raw.startsWith('text=')) {
    return { strategy: 'text', value: raw.slice('text='.length) };
  }
  if (raw.startsWith('label=')) {
    return { strategy: 'label', value: raw.slice('label='.length) };
  }
  if (raw.startsWith('placeholder=')) {
    return { strategy: 'placeholder', value: raw.slice('placeholder='.length) };
  }
  // 支持简写：role=button[name="提交"] 或 role=button
  const roleMatch = raw.match(/^role=([a-zA-Z0-9_-]+)(?:\[name=(["'])(.*)\2\])?$/);
  if (roleMatch) {
    return {
      strategy: 'role',
      value: roleMatch[1],
      ...(roleMatch[3] !== undefined ? { name: roleMatch[3] } : {}),
    };
  }
  return { strategy: 'css', value: raw };
}

export function describeTarget(target: TargetSelector): string {
  const t = normalizeTarget(target);
  const framePart = t.frames?.length ? `frames=[${t.frames.join(' -> ')}] >> ` : '';
  const namePart = t.name !== undefined ? ` name=${String(t.name)}` : '';
  return `${framePart}${t.strategy}:${t.value}${namePart}`;
}

function buildLocator(page: Page, target: StructuredTarget): Locator {
  let scope: Page | FrameLocator = page;
  if (target.frames?.length) {
    for (const frameSel of target.frames) {
      scope = scope.frameLocator(frameSel);
    }
  }
  switch (target.strategy) {
    case 'testid':
      return scope.getByTestId(target.value);
    case 'role':
      return scope.getByRole(target.value as Parameters<Page['getByRole']>[0], {
        ...(target.name !== undefined ? { name: target.name } : {}),
        ...(target.exact !== undefined ? { exact: target.exact } : {}),
      });
    case 'text':
      return scope.getByText(target.value, { exact: target.exact ?? false });
    case 'label':
      return scope.getByLabel(target.value, { exact: target.exact ?? false });
    case 'placeholder':
      return scope.getByPlaceholder(target.value, { exact: target.exact ?? false });
    case 'xpath': {
      const expr = target.value.startsWith('xpath=') ? target.value : `xpath=${target.value}`;
      return scope.locator(expr);
    }
    case 'css':
    default:
      // Playwright 默认 CSS 引擎原生支持穿透 Open Shadow DOM（含嵌套 shadow root）
      return scope.locator(target.value);
  }
}

async function inspectLocatorMatches(locator: Locator, limit = 10): Promise<ElementSummary[]> {
  try {
    return await locator.evaluateAll((nodes, max) => {
      return nodes.slice(0, max).map((el) => {
        const htmlEl = el as HTMLElement;
        const rect = htmlEl.getBoundingClientRect ? htmlEl.getBoundingClientRect() : { width: 0, height: 0 };
        return {
          tag: (el.tagName || '').toLowerCase(),
          id: htmlEl.id || '',
          testId: el.getAttribute?.('data-testid') || '',
          role: el.getAttribute?.('role') || '',
          ariaLabel: el.getAttribute?.('aria-label') || '',
          text: (el.textContent || '').replace(/\s+/g, ' ').trim().slice(0, 80),
          visible: rect.width > 0 && rect.height > 0,
        };
      });
    }, limit);
  } catch {
    return [];
  }
}

async function collectInteractiveCandidates(page: Page, frames?: string[]): Promise<ElementSummary[]> {
  try {
    let scope: Page | FrameLocator = page;
    if (frames?.length) {
      for (const f of frames) scope = scope.frameLocator(f);
    }
    // 使用穿透 Shadow DOM 的 CSS 选择器采集可见可交互元素用于诊断
    const interactive = scope.locator('button, a, input, select, textarea, [role="button"], [data-testid]');
    const all = await inspectLocatorMatches(interactive, 20);
    return all.filter((c) => c.visible).slice(0, 8);
  } catch {
    return [];
  }
}

function isStrictViolationError(err: unknown): boolean {
  const msg = err instanceof Error ? err.message : String(err);
  return msg.includes('strict mode violation');
}

function isTransientDomError(err: unknown): boolean {
  const msg = err instanceof Error ? err.message : String(err);
  return (
    msg.includes('detached') ||
    msg.includes('Execution context was destroyed') ||
    msg.includes('Frame was detached') ||
    msg.includes('Element is not attached')
  );
}

/**
 * 精准定位封装页：所有交互内置自动等待 + 可操作性检查 + 严格唯一性断言 + 动态重建重试。
 */
export class SmartPage {
  readonly page: Page;
  private readonly defaultTimeout: number;

  constructor(page: Page, defaultTimeout = 8000) {
    this.page = page;
    this.defaultTimeout = defaultTimeout;
  }

  /**
   * 严格唯一性定位：
   * - 持续等待直到目标元素进入所需状态（默认 visible）；
   * - 若命中多个（>1），立刻抛出 AmbiguousElementError（附带全部候选摘要）；
   * - 若超时未命中（0），抛出 ElementNotFoundError（附带页面候选元素摘要）；
   * - 严禁静默取第一个。
   */
  async locateUnique(target: TargetSelector, opts: LocateOptions = {}): Promise<Locator> {
    const normalized = normalizeTarget(target);
    const timeout = opts.timeout ?? this.defaultTimeout;
    const state = opts.state ?? 'visible';
    const desc = describeTarget(normalized);
    const locator = buildLocator(this.page, normalized);
    const deadline = Date.now() + timeout;

    while (true) {
      const remaining = Math.max(1, deadline - Date.now());
      try {
        // Playwright waitFor 原生启用 strict mode：
        // - 0 个元素时自动等待直至出现并满足 state 或超时
        // - >=2 个元素时立刻以 strict mode violation 失败，不空等
        await locator.waitFor({ state, timeout: remaining });
        const count = await locator.count();
        if (count === 1) {
          return locator;
        }
        if (count > 1) {
          const matches = await inspectLocatorMatches(locator);
          throw new AmbiguousElementError(desc, this.page.url(), count, matches);
        }
        // count 瞬时变为 0（元素刚挂载就被卸载重建），在剩余超时内继续等待
        if (Date.now() >= deadline) {
          const candidates = await collectInteractiveCandidates(this.page, normalized.frames);
          throw new ElementNotFoundError(desc, this.page.url(), timeout, candidates);
        }
      } catch (err) {
        if (err instanceof AmbiguousElementError || err instanceof ElementNotFoundError) {
          throw err;
        }
        if (isStrictViolationError(err)) {
          const count = await locator.count().catch(() => 2);
          const matches = await inspectLocatorMatches(locator);
          throw new AmbiguousElementError(desc, this.page.url(), Math.max(2, count), matches);
        }
        if (isTransientDomError(err) && Date.now() < deadline) {
          continue;
        }
        // 超时或其他未命中场景，确认是歧义还是未找到
        const count = await locator.count().catch(() => 0);
        if (count > 1) {
          const matches = await inspectLocatorMatches(locator);
          throw new AmbiguousElementError(desc, this.page.url(), count, matches);
        }
        const candidates = await collectInteractiveCandidates(this.page, normalized.frames);
        throw new ElementNotFoundError(desc, this.page.url(), timeout, candidates);
      }
    }
  }

  /** 带自动等待、唯一性校验与 DOM 重建容错的动作执行器。 */
  private async runAction<T>(
    target: TargetSelector,
    timeout: number,
    action: (locator: Locator, remainingMs: number) => Promise<T>,
  ): Promise<T> {
    const normalized = normalizeTarget(target);
    const desc = describeTarget(normalized);
    const deadline = Date.now() + timeout;

    while (true) {
      const remaining = Math.max(1, deadline - Date.now());
      const locator = await this.locateUnique(normalized, { timeout: remaining, state: 'visible' });
      const actionRemaining = Math.max(1, deadline - Date.now());
      try {
        return await action(locator, actionRemaining);
      } catch (err) {
        if (err instanceof AmbiguousElementError || err instanceof ElementNotFoundError) {
          throw err;
        }
        if (isStrictViolationError(err)) {
          const count = await locator.count().catch(() => 2);
          const matches = await inspectLocatorMatches(locator);
          throw new AmbiguousElementError(desc, this.page.url(), Math.max(2, count), matches);
        }
        // 元素在 locateUnique 与动作触发瞬间被卸载并重建时，利用剩余超时重入等待重建完成
        if (isTransientDomError(err) && Date.now() < deadline) {
          continue;
        }
        throw err;
      }
    }
  }

  async click(target: TargetSelector, opts: { timeout?: number } = {}): Promise<void> {
    const timeout = opts.timeout ?? this.defaultTimeout;
    await this.runAction(target, timeout, (loc, rem) => loc.click({ timeout: rem }));
  }

  async fill(target: TargetSelector, value: string, opts: { timeout?: number } = {}): Promise<void> {
    const timeout = opts.timeout ?? this.defaultTimeout;
    await this.runAction(target, timeout, (loc, rem) => loc.fill(value, { timeout: rem }));
  }

  async getText(target: TargetSelector, opts: { timeout?: number } = {}): Promise<string> {
    const timeout = opts.timeout ?? this.defaultTimeout;
    return this.runAction(target, timeout, async (loc, rem) => ((await loc.textContent({ timeout: rem })) || '').trim());
  }

  async getValue(target: TargetSelector, opts: { timeout?: number } = {}): Promise<string> {
    const timeout = opts.timeout ?? this.defaultTimeout;
    return this.runAction(target, timeout, (loc, rem) => loc.inputValue({ timeout: rem }));
  }

  async expectVisible(target: TargetSelector, opts: { timeout?: number } = {}): Promise<Locator> {
    return this.locateUnique(target, { timeout: opts.timeout ?? this.defaultTimeout, state: 'visible' });
  }

  async expectText(target: TargetSelector, expected: string | RegExp, opts: { timeout?: number } = {}): Promise<void> {
    const timeout = opts.timeout ?? this.defaultTimeout;
    const deadline = Date.now() + timeout;
    const desc = describeTarget(target);
    let lastText = '';
    let everFound = false;

    while (true) {
      const remaining = deadline - Date.now();
      if (remaining <= 0 && everFound) {
        throw new Error(
          `[AssertionError] 元素文本不符合预期（超时 ${timeout}ms）\n选择器: ${desc}\n预期: ${String(expected)}\n实际: ${JSON.stringify(lastText)}`,
        );
      }
      let locator: Locator;
      try {
        locator = await this.locateUnique(target, { timeout: Math.max(50, remaining), state: 'visible' });
        everFound = true;
      } catch (err) {
        // 如果元素此前已稳定定位，只是最后收尾窗口预算耗尽，归因仍应为站点断言失败而非选择器缺失
        if (everFound && err instanceof ElementNotFoundError) {
          throw new Error(
            `[AssertionError] 元素文本不符合预期（超时 ${timeout}ms）\n选择器: ${desc}\n预期: ${String(expected)}\n实际: ${JSON.stringify(lastText)}`,
          );
        }
        throw err;
      }
      const text = (
        (await locator.textContent({ timeout: Math.max(50, deadline - Date.now()) }).catch(() => '')) || ''
      ).trim();
      lastText = text;
      const matched = typeof expected === 'string' ? text.includes(expected) : expected.test(text);
      if (matched) return;

      if (Date.now() >= deadline) {
        throw new Error(
          `[AssertionError] 元素文本不符合预期（超时 ${timeout}ms）\n选择器: ${desc}\n预期: ${String(expected)}\n实际: ${JSON.stringify(lastText)}`,
        );
      }
      // 等待 DOM 下一帧/变更（不写固定 sleep，用页面内 MutationObserver 响应式唤醒）
      const waitBudget = Math.min(200, Math.max(1, deadline - Date.now()));
      await this.page
        .evaluate((ms) => {
          return new Promise<void>((resolve) => {
            const timer = setTimeout(() => {
              obs.disconnect();
              resolve();
            }, ms);
            const obs = new MutationObserver(() => {
              clearTimeout(timer);
              obs.disconnect();
              resolve();
            });
            obs.observe(document.documentElement || document.body, {
              childList: true,
              subtree: true,
              characterData: true,
            });
          });
        }, waitBudget)
        .catch(() => undefined);
    }
  }
}

export function smartPage(page: Page, defaultTimeout = 8000): SmartPage {
  return new SmartPage(page, defaultTimeout);
}
