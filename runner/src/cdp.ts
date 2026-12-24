import { browserManager } from "./browser";

export interface CdpProbeOptions {
  url: string;
  throttlePreset?: "none" | "slow_3g" | "offline";
  timeoutMs?: number;
}

export interface CdpProbeResult {
  ok: boolean;
  url: string;
  metrics: Record<string, number>;
  jsExceptions: string[];
  consoleErrors: string[];
  error?: string;
}

export async function runCdpProbe(opts: CdpProbeOptions): Promise<CdpProbeResult> {
  const timeoutMs = opts.timeoutMs ?? 15000;
  const jsExceptions: string[] = [];
  const consoleErrors: string[] = [];

  try {
    return await browserManager.withPage(
      async ({ page, context }) => {
        const cdp = await context.context.newCDPSession(page);
        await cdp.send("Performance.enable");
        await cdp.send("Runtime.enable");

        cdp.on("Runtime.exceptionThrown", (ev: any) => {
          const desc =
            ev?.exceptionDetails?.exception?.description || ev?.exceptionDetails?.text || "Unknown JS Exception";
          jsExceptions.push(String(desc));
        });
        cdp.on("Runtime.consoleAPICalled", (ev: any) => {
          if (ev?.type === "error") {
            const msg = (ev.args || []).map((a: any) => a.value ?? a.description ?? "").join(" ");
            consoleErrors.push(msg);
          }
        });

        if (opts.throttlePreset === "slow_3g") {
          await cdp.send("Network.enable");
          await cdp.send("Network.emulateNetworkConditions", {
            offline: false,
            latency: 400,
            downloadThroughput: (400 * 1024) / 8,
            uploadThroughput: (400 * 1024) / 8,
          });
        } else if (opts.throttlePreset === "offline") {
          await cdp.send("Network.enable");
          await cdp.send("Network.emulateNetworkConditions", {
            offline: true,
            latency: 0,
            downloadThroughput: 0,
            uploadThroughput: 0,
          });
        }

        await page.goto(opts.url, { waitUntil: "networkidle", timeout: timeoutMs });
        const rawMetrics = (await cdp.send("Performance.getMetrics")) as {
          metrics?: Array<{ name: string; value: number }>;
        };
        const metrics: Record<string, number> = {};
        for (const m of rawMetrics.metrics || []) {
          if (["JSHeapUsedSize", "JSHeapTotalSize", "Nodes", "LayoutCount", "ScriptDuration"].includes(m.name)) {
            metrics[m.name] = m.value;
          }
        }

        return {
          ok: jsExceptions.length === 0,
          url: opts.url,
          metrics,
          jsExceptions,
          consoleErrors,
        };
      },
      { label: "cdp-probe" },
    );
  } catch (err: any) {
    return {
      ok: false,
      url: opts.url,
      metrics: {},
      jsExceptions,
      consoleErrors,
      error: String(err?.message || err),
    };
  }
}
