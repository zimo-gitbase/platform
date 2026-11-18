/**
 * 代码执行内部函数：移植 Django apps/executions/services.py 的
 * run_code_content / run_artifact_code / evidence_of，供 executions 域后续复用或对齐。
 *
 * - Python 路径：临时目录写 conftest(base_url fixture) + test_generated.py，
 *   子进程跑 `python -m pytest -q`（解释器可用 PYTHON_BIN 覆盖，默认 python3；
 *   Django 用 sys.executable，部署时把 PYTHON_BIN 指向平台后端 venv 即可等价）。
 * - TS 路径：走 runner HTTP（见 ts-runner.ts 的 runTsSpec）。
 * 与 Django 的一处差异：run_with_autofix 的自动补齐（provision）未移植——
 * 那是 executions 域的环境自检 machinery，本函数按未开启 autofix 的行为执行。
 */
import { spawn } from 'child_process';
import { promises as fs } from 'fs';
import * as os from 'os';
import * as path from 'path';
import { pyRepr } from './text-utils';
import { runTsSpec } from './ts-runner';

export interface RunOutcome {
  passed: boolean; skipped: boolean; exit_code: number; output: string;
  engine?: string; runner_job_id?: string; tests?: any[]; artifacts?: Record<string, any>;
  [key: string]: any;
}

export function pythonBin(): string {
  return process.env.PYTHON_BIN || 'python3';
}

interface ProcResult {
  code: number | null; stdout: string; stderr: string;
  error?: Error; timedOut: boolean;
}

function runProcess(bin: string, args: string[], opts: { cwd?: string; timeoutMs: number }): Promise<ProcResult> {
  return new Promise((resolve) => {
    let stdout = '';
    let stderr = '';
    let timedOut = false;
    let settled = false;
    const child = spawn(bin, args, { cwd: opts.cwd });
    const timer = setTimeout(() => {
      timedOut = true;
      child.kill('SIGKILL');
    }, opts.timeoutMs);
    child.stdout.on('data', (d) => { stdout += d.toString('utf-8'); });
    child.stderr.on('data', (d) => { stderr += d.toString('utf-8'); });
    child.on('error', (error) => {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      resolve({ code: null, stdout, stderr, error, timedOut });
    });
    child.on('close', (code) => {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      resolve({ code, stdout, stderr, timedOut });
    });
  });
}

const COMPILE_SCRIPT = [
  'import sys',
  'path, name = sys.argv[1], sys.argv[2]',
  "with open(path, encoding='utf-8') as f:",
  '    src = f.read()',
  'try:',
  "    compile(src, name, 'exec')",
  "    sys.stdout.write('compile ok')",
  'except SyntaxError as exc:',
  "    sys.stdout.write('SyntaxError: ' + str(exc))",
  '    sys.exit(1)',
].join('\n');

/**
 * 与 Django compile(content, filename, 'exec') 等价的语法检查：
 * 在子进程里用同一 CPython compile 语义跑，输出 'compile ok' 或 'SyntaxError: ...'。
 */
export async function compileCheck(
  content: string, filename: string,
): Promise<{ ok: boolean; output: string }> {
  const tmp = await fs.mkdtemp(path.join(os.tmpdir(), 'platform-compile-'));
  try {
    const file = path.join(tmp, 'content.py');
    await fs.writeFile(file, content, 'utf-8');
    const res = await runProcess(pythonBin(), ['-c', COMPILE_SCRIPT, file, filename],
      { timeoutMs: 30000 });
    if (res.error) throw res.error;
    return { ok: res.code === 0, output: res.stdout.replace(/\n$/, '') };
  } finally {
    await fs.rm(tmp, { recursive: true, force: true }).catch(() => undefined);
  }
}

/** 移植 run_code_content：隔离临时目录子进程跑 pytest。 */
export async function runCodeContent(
  content: string, baseUrl = '', timeout = 60,
): Promise<RunOutcome> {
  const tmp = await fs.mkdtemp(path.join(os.tmpdir(), 'platform-run-'));
  try {
    await fs.writeFile(
      path.join(tmp, 'conftest.py'),
      'import pytest\n\n\n@pytest.fixture\ndef base_url() -> str:\n    return ' + pyRepr(baseUrl) + '\n',
      'utf-8',
    );
    const testPath = path.join(tmp, 'test_generated.py');
    await fs.writeFile(testPath, content, 'utf-8');
    const res = await runProcess(pythonBin(), ['-m', 'pytest', '-q', testPath],
      { cwd: tmp, timeoutMs: timeout * 1000 });
    if (res.timedOut) {
      return { passed: false, skipped: false, exit_code: -1, output: `执行超时 ${timeout}s` };
    }
    if (res.error) {
      // pytest 子进程拉起失败等环境问题：降级为编译检查并明确标注（同 Django except 分支）
      try {
        const check = await compileCheck(content, 'test_generated.py');
        if (check.ok) {
          return {
            passed: true, skipped: false, exit_code: 0,
            output: `[降级模式] pytest 不可用（${res.error.message}），仅完成语法编译检查`,
          };
        }
        return { passed: false, skipped: false, exit_code: 1, output: check.output };
      } catch {
        return { passed: false, skipped: false, exit_code: 1, output: `[降级模式] pytest 不可用（${res.error.message}），且语法检查未能执行` };
      }
    }
    const output = (res.stdout || '') + (res.stderr || '');
    const exitCode = res.code ?? 1;
    // 全部用例因环境缺失被 skip 时 pytest 退出码可能是 5：属环境问题，不算产品失败
    const skippedOnly = output.includes('skipped') && !output.includes('failed')
      && !output.toLowerCase().includes('error');
    if (exitCode !== 0 && skippedOnly) {
      return { passed: true, skipped: true, exit_code: exitCode, output: '[环境跳过] ' + output.slice(-8000) };
    }
    return { passed: exitCode === 0, skipped: false, exit_code: exitCode, output: output.slice(-8000) };
  } finally {
    await fs.rm(tmp, { recursive: true, force: true }).catch(() => undefined);
  }
}

/**
 * 移植 run_artifact_code：TS 工件走 runner，其余走 pytest。
 * artifact 只需带 language 字段（或为 null）。executions 域可直接复用本函数。
 */
export async function runArtifact(
  artifact: { language?: string } | null,
  content: string, baseUrl = '',
  matrix?: { browsers?: string[]; devices?: string[] } | null,
): Promise<RunOutcome> {
  if (artifact && (artifact.language ?? 'py') === 'ts') {
    const outcome = await runTsSpec(content, baseUrl, 120, matrix);
    if (outcome) return outcome;
    return {
      passed: true, skipped: true, exit_code: 0, engine: 'playwright-ts',
      output: '[环境跳过] 该用例为 TypeScript 代码，但未配置 TS 执行服务地址' +
        '（EXECUTOR_TS_URL）。启动 platform/runner 并设置该环境变量后重新执行。',
    };
  }
  return runCodeContent(content, baseUrl);
}

/** 移植 evidence_of：把 outcome 收敛为 ExecutionResult.evidence 结构。 */
export function evidenceOf(outcome: RunOutcome): Record<string, any> {
  const evidence: Record<string, any> = { output: outcome.output, exit_code: outcome.exit_code };
  if (outcome.engine) evidence.engine = outcome.engine;
  if (outcome.runner_job_id) evidence.runner_job_id = outcome.runner_job_id;
  if (outcome.tests && outcome.tests.length) evidence.tests = outcome.tests;
  if (outcome.artifacts && Object.keys(outcome.artifacts).length) evidence.artifacts = outcome.artifacts;
  return evidence;
}
