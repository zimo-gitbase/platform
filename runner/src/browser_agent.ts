import { chromium } from "playwright";

export interface BrowserAgentOptions {
  startUrl: string;
  goal?: string;
  maxSteps?: number;
  timeoutMs?: number;
}

export interface BrowserStepLog {
  step: number;
  action: string;
  target: string;
  urlAfter: string;
  latencyMs: number;
  jsExceptions: string[];
}

export async function runAutonomousBrowserAgent(opts: BrowserAgentOptions) {
  const maxSteps = opts.maxSteps ?? 10;
  const timeoutMs = opts.timeoutMs ?? 15000;
  const browser = await chromium.launch({ headless: true });
  const steps: BrowserStepLog[] = [];
  const visited = new Set<string>();

  try {
    const context = await browser.newContext();
    const page = await context.newPage();
    const cdp = await context.newCDPSession(page);
    await cdp.send("Runtime.enable");

    let stepExceptions: string[] = [];
    cdp.on("Runtime.exceptionThrown", (ev: any) => {
      const desc = ev?.exceptionDetails?.exception?.description || ev?.exceptionDetails?.text || "JS Exception";
      stepExceptions.push(String(desc));
    });

    await page.goto(opts.startUrl, { waitUntil: "domcontentloaded", timeout: timeoutMs });

    for (let step = 1; step <= maxSteps; step++) {
      stepExceptions = [];
      const t0 = Date.now();

      // Observe: 毫秒级提取当前页面可见可交互元素
      const candidates = await page.evaluate(() => {
        const els = Array.from(document.querySelectorAll("button, a, input, [role='button']"));
        return els
          .filter((el) => {
            const rect = el.getBoundingClientRect();
            return rect.width > 0 && rect.height > 0;
          })
          .slice(0, 30)
          .map((el, idx) => ({
            idx,
            tag: el.tagName.toLowerCase(),
            type: (el as HTMLInputElement).type || "",
            text: (el.textContent || "").trim().slice(0, 40),
            id: el.id || "",
          }));
      });

      const nextTarget = candidates.find((c) => !visited.has(`${c.tag}:${c.id}:${c.text}`));
      if (!nextTarget) break;

      const key = `${nextTarget.tag}:${nextTarget.id}:${nextTarget.text}`;
      visited.add(key);

      let action = "click";
      try {
        const locator = nextTarget.id
          ? page.locator(`#${nextTarget.id}`).first()
          : nextTarget.text
            ? page.getByText(nextTarget.text, { exact: false }).first()
            : page.locator(nextTarget.tag).nth(nextTarget.idx);

        if (nextTarget.tag === "input" && !["submit", "button"].includes(nextTarget.type)) {
          action = "fill";
          await locator.fill("test_value", { timeout: 3000 });
        } else {
          await locator.click({ timeout: 3000 });
        }
      } catch {
        // 元素不可交互时跳过继续下一步
      }

      steps.push({
        step,
        action,
        target: nextTarget.text || nextTarget.id || nextTarget.tag,
        urlAfter: page.url(),
        latencyMs: Date.now() - t0,
        jsExceptions: [...stepExceptions],
      });
    }

    return { ok: true, startUrl: opts.startUrl, totalSteps: steps.length, steps };
  } catch (err: any) {
    return { ok: false, startUrl: opts.startUrl, totalSteps: steps.length, steps, error: String(err?.message || err) };
  } finally {
    await browser.close();
  }
}
