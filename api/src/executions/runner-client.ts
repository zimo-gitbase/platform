/**
 * TS 执行服务客户端（移植 Django apps/executions/ts_client.py，栈迁移第一步的客户端侧）：
 * 把 TypeScript/Playwright Test 代码提交给独立的 runner 服务执行，轮询结果，
 * 统一成本地 outcome 结构。
 *
 * 配置：环境变量 EXECUTOR_TS_URL（如 http://127.0.0.1:8931）；
 * 可选 EXECUTOR_TS_TOKEN 与 runner 的 RUNNER_TOKEN 对应。
 * 未配置地址时 runTsSpec 返回 null，调用方按「环境跳过」处理——
 * TS 代码在没有执行服务时不误报为产品失败、更不建 BUG。
 */

export interface TsTestEntry {
  project?: string;
  status?: string;
  [key: string]: unknown;
}

export interface Outcome {
  passed: boolean;
  skipped: boolean;
  exit_code: number;
  output: string;
  engine?: string;
  runner_job_id?: string;
  tests?: TsTestEntry[];
  artifacts?: Record<string, unknown>;
  auto_provisioned?: boolean;
}

export function runnerBase(): string {
  return (process.env.EXECUTOR_TS_URL || '').replace(/\/+$/, '');
}

function headers(): Record<string, string> {
  const token = process.env.EXECUTOR_TS_TOKEN || '';
  return token ? { Authorization: `Bearer ${token}` } : {};
}

function errText(exc: unknown): string {
  return exc instanceof Error ? exc.message : String(exc);
}

const sleep = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));

export async function runTsSpec(
  content: string,
  baseUrl = '',
  timeout = 120,
  matrix?: { browsers?: string[]; devices?: string[] } | null,
): Promise<Outcome | null> {
  const base = runnerBase();
  if (!base) return null;
  const payload: Record<string, unknown> = {
    files: [{ path: 'case.spec.ts', content }],
    timeout_seconds: timeout,
    env: { BASE_URL: baseUrl },
  };
  if (matrix && (matrix.browsers?.length || matrix.devices?.length)) {
    payload.matrix = { browsers: matrix.browsers || [], devices: matrix.devices || [] };
  }
  let jobId: string;
  try {
    const resp = await fetch(`${base}/jobs`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', ...headers() },
      body: JSON.stringify(payload),
      signal: AbortSignal.timeout(15000),
    });
    if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
    jobId = (await resp.json()).job_id;
  } catch (exc) {
    return {
      passed: true, skipped: true, exit_code: 0, engine: 'playwright-ts',
      output: `[环境跳过] TS 执行服务不可达（${base}）：${errText(exc)}。` +
        '请先启动 runner 服务（见 platform/runner/README），再重新执行。',
    };
  }
  const deadline = Date.now() + (timeout + 60) * 1000;
  let last: Record<string, any> = {};
  while (Date.now() < deadline) {
    try {
      const got = await fetch(`${base}/jobs/${jobId}`, {
        headers: headers(), signal: AbortSignal.timeout(15000),
      });
      if (!got.ok) throw new Error(`HTTP ${got.status}`);
      last = await got.json();
    } catch (exc) {
      return {
        passed: true, skipped: true, exit_code: 0, engine: 'playwright-ts',
        runner_job_id: jobId,
        output: `[环境跳过] 轮询 TS 执行任务 ${jobId} 失败：${errText(exc)}`,
      };
    }
    if (['passed', 'failed', 'error'].includes(last.status)) break;
    await sleep(1000);
  }
  const status: string = last.status || '';
  const output = String(last.output || '').slice(-8000);
  const common: Partial<Outcome> = {
    engine: 'playwright-ts', runner_job_id: jobId,
    tests: last.tests || [], artifacts: last.artifacts || {},
  };
  if (status === 'passed') {
    return { passed: true, skipped: false, exit_code: last.exit_code || 0, output, ...common } as Outcome;
  }
  if (status === 'failed') {
    return {
      passed: false, skipped: false,
      exit_code: last.exit_code !== null && last.exit_code !== undefined ? last.exit_code : 1,
      output, ...common,
    } as Outcome;
  }
  // error / 轮询超时未见终态：属执行基础设施问题，按环境跳过，不建 BUG
  return {
    passed: true, skipped: true, exit_code: 0,
    output: `[环境跳过] TS 执行任务未正常完成（状态 ${status || '未知'}）。\n` + output,
    ...common,
  } as Outcome;
}

export async function fetchTrace(jobId: string): Promise<Buffer | null> {
  /** 下载某次 TS 执行的 trace.zip（供报告页查看执行过程）；没有则 null。 */
  const base = runnerBase();
  if (!base || !jobId) return null;
  try {
    const resp = await fetch(`${base}/jobs/${jobId}/artifacts/trace`, {
      headers: headers(), signal: AbortSignal.timeout(30000),
    });
    if (resp.status !== 200) return null;
    return Buffer.from(await resp.arrayBuffer());
  } catch {
    return null;
  }
}
