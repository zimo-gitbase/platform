import { browserManager, smartPage, type TargetSelector } from "./browser";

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
  error?: string;
}

export async function runAutonomousBrowserAgent(opts: BrowserAgentOptions) {
  const maxSteps = opts.maxSteps ?? 10;
  const timeoutMs = opts.timeoutMs ?? 15000;
  const steps: BrowserStepLog[] = [];
  const visited = new Set<string>();

  try {
    return await browserManager.withPage(
      async ({ page, context }) => {
        const sp = smartPage(page, 3000);
        const cdp = await context.context.newCDPSession(page);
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

          const candidates = await page.evaluate(() => {
            const els = Array.from(document.querySelectorAll("button, a, input, [role='button']"));
            return els
              .filter((el) => {
                const rect = el.getBoundingClientRect();
                return rect.width > 0 && rect.height > 0;
              })
              .slice(0, 30)
              .map((el) => ({
                tag: el.tagName.toLowerCase(),
                type: (el as HTMLInputElement).type || "",
                text: (el.textContent || "").trim().slice(0, 40),
                id: el.id || "",
                testId: el.getAttribute("data-testid") || "",
                ariaLabel: el.getAttribute("aria-label") || "",
              }));
          });

          const nextTarget = candidates.find(
            (c) => (c.testId || c.id || c.ariaLabel || c.text) && !visited.has(`${c.tag}:${c.testId}:${c.id}:${c.text}`),
          );
          if (!nextTarget) break;

          const key = `${nextTarget.tag}:${nextTarget.testId}:${nextTarget.id}:${nextTarget.text}`;
          visited.add(key);

          // 严格唯一选择器构造：严禁 .first() / .nth() 静默取值，歧义时记录清晰诊断
          const selector: TargetSelector = nextTarget.testId
            ? { strategy: "testid", value: nextTarget.testId }
            : nextTarget.id
              ? { strategy: "css", value: `#${nextTarget.id}` }
              : nextTarget.ariaLabel
                ? { strategy: "label", value: nextTarget.ariaLabel, exact: true }
                : { strategy: "text", value: nextTarget.text, exact: true };

          let action = "click";
          let stepError: string | undefined;
          try {
            if (nextTarget.tag === "input" && !["submit", "button"].includes(nextTarget.type)) {
              action = "fill";
              await sp.fill(selector, "test_value", { timeout: 3000 });
            } else {
              await sp.click(selector, { timeout: 3000 });
            }
          } catch (err: any) {
            stepError = String(err?.message || err);
          }

          steps.push({
            step,
            action,
            target: nextTarget.testId || nextTarget.id || nextTarget.ariaLabel || nextTarget.text,
            urlAfter: page.url(),
            latencyMs: Date.now() - t0,
            jsExceptions: [...stepExceptions],
            ...(stepError ? { error: stepError } : {}),
          });
        }

        return { ok: true, startUrl: opts.startUrl, totalSteps: steps.length, steps };
      },
      { label: "browser-agent" },
    );
  } catch (err: any) {
    return {
      ok: false,
      startUrl: opts.startUrl,
      totalSteps: steps.length,
      steps,
      error: String(err?.message || err),
    };
  }
}
