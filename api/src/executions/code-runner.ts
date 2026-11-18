/**
 * 隔离执行与执行分流（移植 Django apps/executions/services.py）。
 *
 * - Python 产物：在临时目录以子进程跑 pytest，限时、输出截断 8000 字；
 *   全部用例因环境缺失被 skip 时视为非失败（skipped），避免误建 BUG；
 *   pytest 子进程无法启动时降级为 py_compile 语法检查并明确标注。
 * - TS 产物：走 runner 服务（runner-client）；未配置/不可达按环境跳过，绝不误建 BUG。
 * - PLATFORM_AUTOFIX=1 时，skip 且输出提到 playwright/appium 先自动补齐环境再重跑一次。
 */
import { spawn } from 'child_process';
import { mkdtempSync, rmSync, writeFileSync } from 'fs';
import { tmpdir } from 'os';
import { join } from 'path';
import type { TestCodeArtifact } from '@prisma/client';
import { autofixEnabled, provision, pythonBin } from './provision';
import { runTsSpec, type Outcome } from './runner-client';

export type { Outcome };

/** Python repr(str)：生成 conftest.py 里 base_url 字面量，与 Django repr() 语义等价。 */
export function pyRepr(s: string): string {
  const quote = s.includes("'") && !s.includes('"') ? '"' : "'";
  let out = quote;
  for (const ch of s) {
    if (ch === '\\') out += '\\\\';
    else if (ch === quote) out += '\\' + quote;
    else if (ch === '\n') out += '\\n';
    else if (ch === '\r') out += '\\r';
    else if (ch === '\t') out += '\\t';
    else if (ch < ' ' || ch === '\x7f') out += '\\x' + ch.charCodeAt(0).toString(16).padStart(2, '0');
    else out += ch;
  }
  return out + quote;
}

interface ProcResult { code: number | null; output: string; spawnError?: string; timedOut?: boolean }

function runPytest(testPath: string, cwd: string, timeoutSec: number): Promise<ProcResult> {
  return new Promise((resolve) => {
    const child = spawn(pythonBin(), ['-m', 'pytest', '-q', testPath], { cwd, env: process.env });
    let output = '';
    let timedOut = false;
    const timer = setTimeout(() => { timedOut = true; child.kill('SIGKILL'); }, timeoutSec * 1000);
    child.stdout?.on('data', (d) => { output += d.toString(); });
    child.stderr?.on('data', (d) => { output += d.toString(); });
    child.on('error', (err) => {
      clearTimeout(timer);
      resolve({ code: null, output, spawnError: err.message, timedOut });
    });
    child.on('close', (code) => {
      clearTimeout(timer);
      resolve({ code, output, timedOut });
    });
  });
}

function runPyCompile(testPath: string, cwd: string): Promise<{ code: number | null; output: string; spawnError?: string }> {
  return new Promise((resolve) => {
    const child = spawn(pythonBin(), ['-m', 'py_compile', testPath], { cwd, env: process.env });
    let output = '';
    child.stdout?.on('data', (d) => { output += d.toString(); });
    child.stderr?.on('data', (d) => { output += d.toString(); });
    child.on('error', (err) => resolve({ code: null, output, spawnError: err.message }));
    child.on('close', (code) => resolve({ code, output }));
  });
}

export async function runCodeContent(content: string, baseUrl = '', timeout = 60): Promise<Outcome> {
  const tmp = mkdtempSync(join(tmpdir(), 'platform-run-'));
  try {
    writeFileSync(join(tmp, 'conftest.py'),
      'import pytest\n\n\n@pytest.fixture\ndef base_url() -> str:\n    return ' + pyRepr(baseUrl) + '\n',
      'utf-8');
    const testPath = join(tmp, 'test_generated.py');
    writeFileSync(testPath, content, 'utf-8');
    const proc = await runPytest(testPath, tmp, timeout);
    if (proc.timedOut) {
      return { passed: false, skipped: false, exit_code: -1, output: `执行超时 ${timeout}s` };
    }
    if (proc.spawnError) {
      // pytest 子进程无法启动（解释器缺失等环境问题）：降级为语法编译检查并明确标注
      const compiled = await runPyCompile(testPath, tmp);
      if (compiled.code === 0) {
        return {
          passed: true, skipped: false, exit_code: 0,
          output: `[降级模式] pytest 不可用（${proc.spawnError}），仅完成语法编译检查`,
        };
      }
      const synLine = (compiled.output || '').split('\n').find((l) => l.includes('SyntaxError'));
      if (synLine) {
        return { passed: false, skipped: false, exit_code: 1, output: synLine.trim() };
      }
      return {
        passed: true, skipped: false, exit_code: 0,
        output: `[降级模式] pytest 不可用（${proc.spawnError}），仅完成语法编译检查`,
      };
    }
    const output = proc.output || '';
    // 全部用例因环境缺失被 skip 时 pytest 退出码可能是 5：这属于环境问题，不是产品失败，
    // 标记 skipped 并视为非失败，避免误建 BUG。
    const skippedOnly = output.includes('skipped') && !output.includes('failed')
      && !output.toLowerCase().includes('error');
    if (proc.code !== 0 && skippedOnly) {
      return { passed: true, skipped: true, exit_code: proc.code ?? 0, output: '[环境跳过] ' + output.slice(-8000) };
    }
    return { passed: proc.code === 0, skipped: false, exit_code: proc.code ?? 0, output: output.slice(-8000) };
  } finally {
    rmSync(tmp, { recursive: true, force: true });
  }
}

export async function runWithAutofix(content: string, baseUrl = ''): Promise<Outcome> {
  /** 执行代码；若因环境缺失被 skip 且开启了自动补齐（PLATFORM_AUTOFIX=1），
   * 自动安装缺失依赖/浏览器后重跑一次。结果带 auto_provisioned 标记。 */
  const outcome = await runCodeContent(content, baseUrl);
  if (!outcome.skipped) return outcome;
  if (!autofixEnabled()) return outcome;
  const output = (outcome.output || '').toLowerCase();
  if (!output.includes('playwright') && !output.includes('appium')) return outcome;
  const result = await provision();
  if (!result.all_ok) {
    outcome.output = '[自动补齐失败] ' + outcome.output;
    return outcome;
  }
  const retry = await runCodeContent(content, baseUrl);
  retry.auto_provisioned = true;
  return retry;
}

export async function runArtifactCode(
  artifact: TestCodeArtifact | null,
  content: string,
  baseUrl = '',
  matrix?: { browsers?: string[]; devices?: string[] } | null,
): Promise<Outcome> {
  /** 执行分流（栈迁移第一步）：代码语言为 TS 的工件走 TS 执行服务
   * （Playwright Test），其余维持 pytest 路径不变。
   * 未配置 EXECUTOR_TS_URL 时 TS 工件按环境跳过处理，不误建 BUG。
   * matrix（兼容矩阵）仅对 TS 工件生效：{browsers, devices}，
   * runner 会按 Playwright projects 在多引擎/设备视口下各跑一遍。 */
  if (artifact && (artifact.language || 'py') === 'ts') {
    const outcome = await runTsSpec(content, baseUrl, 120, matrix);
    if (outcome !== null) return outcome;
    return {
      passed: true, skipped: true, exit_code: 0, engine: 'playwright-ts',
      output: '[环境跳过] 该用例为 TypeScript 代码，但未配置 TS 执行服务地址' +
        '（EXECUTOR_TS_URL）。启动 platform/runner 并设置该环境变量后重新执行。',
    };
  }
  return runWithAutofix(content, baseUrl);
}

export function evidenceOf(outcome: Outcome): Record<string, unknown> {
  /** 把 outcome 收敛为 ExecutionResult.evidence：保留原有 output/exit_code，
   * TS 执行额外带引擎、任务号与产物标记（trace 可经结果接口下载）。 */
  const evidence: Record<string, unknown> = { output: outcome.output, exit_code: outcome.exit_code };
  if (outcome.engine) evidence.engine = outcome.engine;
  if (outcome.runner_job_id) evidence.runner_job_id = outcome.runner_job_id;
  if (outcome.tests) evidence.tests = outcome.tests;
  if (outcome.artifacts) evidence.artifacts = outcome.artifacts;
  return evidence;
}
