/**
 * 环境自动补齐（移植 Django apps/executions/provision.py，Steven 决策 2026-11-13）。
 *
 * 范围：执行侧 Python 依赖（pytest/requests/playwright）与 Playwright Chromium 浏览器。
 * 只往当前 Python 环境里装，不动系统、不动被测项目。所有步骤留日志返回前端展示。
 * 注：NestJS 后端自身不是 Python 进程，这里的 python 指平台执行环境
 * （PLATFORM_PYTHON 环境变量，默认 python3）——与 Django 侧 sys.executable 的角色对应。
 */
import { spawn } from 'child_process';
import { existsSync, readdirSync } from 'fs';
import { homedir } from 'os';
import { join } from 'path';

export function pythonBin(): string {
  return process.env.PLATFORM_PYTHON || 'python3';
}

const PIP_PACKAGES: Record<string, string> = {
  pytest: 'pytest', requests: 'requests', playwright: 'playwright',
};

interface RunResult { code: number | null; stdout: string; stderr: string; spawnError?: string; timedOut?: boolean }

function runCmd(cmd: string[], timeoutSec: number): Promise<RunResult> {
  return new Promise((resolve) => {
    const child = spawn(cmd[0], cmd.slice(1), { env: process.env });
    let stdout = '';
    let stderr = '';
    let timedOut = false;
    const timer = setTimeout(() => { timedOut = true; child.kill('SIGKILL'); }, timeoutSec * 1000);
    child.stdout?.on('data', (d) => { stdout += d.toString(); });
    child.stderr?.on('data', (d) => { stderr += d.toString(); });
    child.on('error', (err) => {
      clearTimeout(timer);
      resolve({ code: null, stdout, stderr, spawnError: err.message, timedOut });
    });
    child.on('close', (code) => {
      clearTimeout(timer);
      resolve({ code, stdout, stderr, timedOut });
    });
  });
}

async function modulePresent(mod: string): Promise<boolean> {
  const r = await runCmd([pythonBin(), '-c',
    `import importlib.util,sys; sys.exit(0 if importlib.util.find_spec("${mod}") else 1)`], 30);
  return r.code === 0;
}

async function pythonVersion(): Promise<string> {
  const r = await runCmd([pythonBin(), '-c', 'import sys; print(sys.version.split()[0])'], 30);
  return (r.stdout || '').trim();
}

function browserInstalled(): boolean {
  const roots = [
    join(homedir(), '.cache', 'ms-playwright'),           // Linux 默认路径
    join(homedir(), 'Library', 'Caches', 'ms-playwright'), // macOS 默认路径
    process.env.PLAYWRIGHT_BROWSERS_PATH || '',
  ];
  return roots.some((root) => {
    if (!root || !existsSync(root)) return false;
    try {
      return readdirSync(root).some((name) => name.startsWith('chromium'));
    } catch {
      return false;
    }
  });
}

export interface ProvisionStatus {
  python: string;
  pytest: boolean;
  requests: boolean;
  playwright: boolean;
  chromium: boolean;
}

export async function provisionStatus(): Promise<ProvisionStatus> {
  return {
    python: await pythonVersion(),
    pytest: await modulePresent('pytest'),
    requests: await modulePresent('requests'),
    playwright: await modulePresent('playwright'),
    chromium: browserInstalled(),
  };
}

async function runStep(cmd: string[], timeout = 600): Promise<{ ok: boolean; tail: string }> {
  const r = await runCmd(cmd, timeout);
  if (r.spawnError) return { ok: false, tail: r.spawnError };
  if (r.timedOut) return { ok: false, tail: `超时 ${timeout}s` };
  const tail = (r.stdout || '').slice(-400) + (r.stderr || '').slice(-400);
  return { ok: r.code === 0, tail: tail.trim() };
}

export interface ProvisionStep { name: string; ok: boolean; detail: string }
export interface ProvisionResult { steps: ProvisionStep[]; status: ProvisionStatus; all_ok: boolean }

export async function provision(dryRun = false): Promise<ProvisionResult> {
  /** 补齐缺失项，返回每一步的结果。dryRun 只报计划不执行。 */
  const steps: ProvisionStep[] = [];
  let st = await provisionStatus();
  const missing = Object.keys(PIP_PACKAGES).filter((mod) => !st[mod as keyof ProvisionStatus]);
  if (missing.length) {
    const pkgs = missing.map((m) => PIP_PACKAGES[m]);
    if (dryRun) {
      steps.push({ name: `安装 Python 依赖 ${JSON.stringify(pkgs)}`, ok: true, detail: '计划安装（dry_run 未执行）' });
    } else {
      const { ok, tail } = await runStep([pythonBin(), '-m', 'pip', 'install', ...pkgs]);
      steps.push({ name: `安装 Python 依赖 ${JSON.stringify(pkgs)}`, ok, detail: tail.slice(-300) });
      st = await provisionStatus();
    }
  } else {
    steps.push({ name: 'Python 依赖（pytest/requests/playwright）', ok: true, detail: '已齐全' });
  }
  if (st.playwright && !st.chromium) {
    if (dryRun) {
      steps.push({ name: '安装 Chromium 浏览器（Playwright）', ok: true, detail: '计划安装（dry_run 未执行）' });
    } else {
      const { ok, tail } = await runStep([pythonBin(), '-m', 'playwright', 'install', 'chromium']);
      steps.push({ name: '安装 Chromium 浏览器（Playwright）', ok, detail: tail.slice(-300) });
    }
  } else if (st.chromium) {
    steps.push({ name: 'Chromium 浏览器', ok: true, detail: '已安装' });
  } else {
    steps.push({ name: 'Chromium 浏览器', ok: false, detail: 'playwright 未就绪，无法安装浏览器' });
  }
  return { steps, status: await provisionStatus(), all_ok: steps.every((s) => s.ok) };
}

export function autofixEnabled(): boolean {
  return process.env.PLATFORM_AUTOFIX === '1';
}
