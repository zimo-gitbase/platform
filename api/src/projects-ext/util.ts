/**
 * 项目扩展域共用小工具：子进程执行、PATH 查找、Django ValueError 口径包装。
 * Django 视图层 raise ValueError 会被 ApiErrorMiddleware 转成
 * 500 {"error": "服务器内部错误：<消息>"}，此处统一对齐（与 codegen 域既有做法一致）。
 */
import { spawn } from 'child_process';
import { accessSync, constants, existsSync } from 'fs';
import { delimiter, join } from 'path';
import { ApiError } from '../common/api-exception.filter';

/** Django ValueError -> 500「服务器内部错误：…」。 */
export function valueError(message: string): ApiError {
  return new ApiError(`服务器内部错误：${message}`, 500);
}

export interface ProcResult {
  code: number | null;
  stdout: string;
  stderr: string;
  timedOut: boolean;
  spawnError?: string;
}

/** 子进程执行（带超时与可选 stdin），不抛错、结果结构化返回。 */
export function runProcess(
  cmd: string[],
  opts: { timeoutSec: number; cwd?: string; input?: string } = { timeoutSec: 60 },
): Promise<ProcResult> {
  return new Promise((resolve) => {
    const child = spawn(cmd[0], cmd.slice(1), {
      cwd: opts.cwd, env: process.env, stdio: ['pipe', 'pipe', 'pipe'],
    });
    let stdout = '';
    let stderr = '';
    let timedOut = false;
    const timer = setTimeout(() => { timedOut = true; child.kill('SIGKILL'); }, opts.timeoutSec * 1000);
    child.stdout?.on('data', (d) => { stdout += d.toString(); });
    child.stderr?.on('data', (d) => { stderr += d.toString(); });
    child.on('error', (err) => {
      clearTimeout(timer);
      resolve({ code: null, stdout, stderr, timedOut, spawnError: err.message });
    });
    child.on('close', (code) => {
      clearTimeout(timer);
      resolve({ code, stdout, stderr, timedOut });
    });
    if (opts.input !== undefined) child.stdin?.write(opts.input);
    child.stdin?.end();
  });
}

/** 等价 shutil.which：PATH 内找可执行文件，返回全路径或 null。 */
export function whichSync(name: string): string | null {
  if (name.includes('/')) return existsSync(name) ? name : null;
  for (const dir of (process.env.PATH || '').split(delimiter)) {
    if (!dir) continue;
    const candidate = join(dir, name);
    try {
      accessSync(candidate, constants.X_OK);
      return candidate;
    } catch { /* 继续找 */ }
  }
  return null;
}

/** Python 真值判断（空 dict/list/str 皆为假），用于 `or` 链的逐字对齐。 */
export function pyTruthy(v: any): boolean {
  if (v === null || v === undefined || v === false || v === 0 || v === '') return false;
  if (Array.isArray(v)) return v.length > 0;
  if (typeof v === 'object') return Object.keys(v).length > 0;
  return true;
}

/** 日期序列化：与平台既有 Nest 模块一致（toISOString）；空值返回 null。 */
export function isoOrNull(d: Date | null | undefined): string | null {
  return d ? d.toISOString() : null;
}
