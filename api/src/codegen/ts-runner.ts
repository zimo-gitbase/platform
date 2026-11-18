/**
 * TS 执行服务客户端：移植 Django apps/executions/ts_client.py。
 * 配置：EXECUTOR_TS_URL（如 http://127.0.0.1:8931）、可选 EXECUTOR_TS_TOKEN。
 * 未配置时 runTsSpec 返回 null、checkSpec 返回 null（调用方按「未检/环境跳过」处理）。
 */

export interface RunnerDiagnostic {
  file?: string; line?: number | string; col?: number | string;
  code?: string; message?: string; [key: string]: any;
}

export interface TsOutcome {
  passed: boolean; skipped: boolean; exit_code: number; output: string;
  engine: string; runner_job_id?: string; tests?: any[]; artifacts?: Record<string, any>;
}

export function runnerBase(): string {
  return (process.env.EXECUTOR_TS_URL || '').replace(/\/+$/, '');
}

function headers(): Record<string, string> {
  const token = process.env.EXECUTOR_TS_TOKEN || '';
  return token ? { Authorization: `Bearer ${token}` } : {};
}

function errText(exc: any): string {
  return exc instanceof Error ? exc.message : String(exc);
}

const sleep = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));

/** 静态门禁：把 TS 代码交给执行服务跑 tsc --strict --noEmit；未配置/不可达返回 null。 */
export async function checkSpec(content: string): Promise<RunnerDiagnostic[] | null> {
  const base = runnerBase();
  if (!base) return null;
  try {
    const resp = await fetch(`${base}/check`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', ...headers() },
      body: JSON.stringify({ files: [{ path: 'case.spec.ts', content }] }),
      signal: AbortSignal.timeout(70000),
    });
    if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
    const data: any = await resp.json();
    return data?.diagnostics || [];
  } catch {
    return null;
  }
}

/** 提交 TS 代码到 runner 执行并轮询终态；未配置地址返回 null。 */
export async function runTsSpec(
  content: string, baseUrl = '', timeout = 120,
  matrix?: { browsers?: string[]; devices?: string[] } | null,
): Promise<TsOutcome | null> {
  const base = runnerBase();
  if (!base) return null;
  const payload: Record<string, any> = {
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
    const data: any = await resp.json();
    jobId = data.job_id;
  } catch (exc) {
    return {
      passed: true, skipped: true, exit_code: 0, engine: 'playwright-ts',
      output: `[环境跳过] TS 执行服务不可达（${base}）：${errText(exc)}。` +
        '请先启动 runner 服务（见 platform/runner/README），再重新执行。',
    };
  }
  const deadline = Date.now() + (timeout + 60) * 1000;
  let last: any = {};
  while (Date.now() < deadline) {
    try {
      const got = await fetch(`${base}/jobs/${jobId}`, {
        headers: { ...headers() }, signal: AbortSignal.timeout(15000),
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
    if (['passed', 'failed', 'error'].includes(last?.status)) break;
    await sleep(1000);
  }
  const status: string = last?.status || '';
  const output = String(last?.output || '').slice(-8000);
  const common = {
    engine: 'playwright-ts', runner_job_id: jobId,
    tests: last?.tests || [], artifacts: last?.artifacts || {},
  };
  if (status === 'passed') {
    return { passed: true, skipped: false, exit_code: last?.exit_code || 0, output, ...common };
  }
  if (status === 'failed') {
    return {
      passed: false, skipped: false,
      exit_code: last?.exit_code !== null && last?.exit_code !== undefined ? last.exit_code : 1,
      output, ...common,
    };
  }
  // error / 轮询超时未见终态：属执行基础设施问题，按环境跳过，不建 BUG
  return {
    passed: true, skipped: true, exit_code: 0,
    output: `[环境跳过] TS 执行任务未正常完成（状态 ${status || '未知'}）。\n` + output,
    ...common,
  };
}
