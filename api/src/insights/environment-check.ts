/**
 * 环境自检（Django `apps/executions/envcheck.py::check_all` 的原生移植）。
 *
 * 目标：告诉用户「缺什么、怎么装、装完怎么复检」，不自动安装。
 * 契约逐键对齐 Django：
 *   顶层 generated_at / os / host_os / guide_overridden / appium_url / platforms / summary
 *   每项 platform / label / available / reason / checks[{name,ok,detail}] / instructions / docs / os
 *   （appium 额外带 drivers，与 Django 一致）
 * platforms 顺序：executor / macos / android / ios / windows / appium。
 *
 * 只用 Node 内置能力（node:child_process、node:fs、node:http、node:https、node:net、node:os），
 * 不引第三方依赖。
 *
 * 探测全部走 `EnvProbes` 注入接口：默认实现是真的打本机/网络，
 * `api/scripts/check-environment.js` 注入 fake 探针做离线契约校验。
 */
import { execFileSync } from 'node:child_process';
import { existsSync } from 'node:fs';
import * as http from 'node:http';
import * as https from 'node:https';
import * as net from 'node:net';
import * as os from 'node:os';
import * as path from 'node:path';
import { Injectable } from '@nestjs/common';
import { PrismaService } from '../prisma/prisma.service';
import { notFound } from '../testcases/testcases.service';
import { djangoIso } from './util';

/** Django DOC_LINKS：逐平台文档链接（macos/executor 为空数组）。 */
const DOC_LINKS: Record<string, string[]> = {
  executor: [],
  android: ['https://developer.android.com/tools/adb'],
  ios: ['https://developer.apple.com/documentation/xcode/simulator'],
  windows: ['https://github.com/microsoft/WinAppDriver'],
  appium: ['https://appium.io/docs/en/latest/quickstart/'],
};

/** Django INSTRUCTIONS：按「被指导的操作系统」给可复制命令。 */
const INSTRUCTIONS: Record<string, Record<string, string[]>> = {
  executor: {
    darwin: [
      'cd runner && npm install && npm run build',
      'EXECUTOR_TS_URL=http://127.0.0.1:8931 npm run start',
      '远程执行机：把 EXECUTOR_TS_URL 改成 http://<host>:8931 后重启后端',
    ],
    linux: [
      'cd runner && npm install && npm run build',
      'EXECUTOR_TS_URL=http://127.0.0.1:8931 npm run start',
    ],
    windows: [
      'cd runner; npm install; npm run build',
      "$env:EXECUTOR_TS_URL='http://127.0.0.1:8931'; npm run start",
    ],
  },
  android: {
    darwin: ['brew install --cask android-platform-tools', 'adb devices', '启动 Android 模拟器或连接真机后重新检测'],
    linux: ['sudo apt install android-tools-adb', 'adb devices'],
    windows: [
      'winget install --id Google.PlatformTools -e',
      '# 或手动下载并解压后加入 PATH（当前窗口）：',
      '$env:Path += ";$env:USERPROFILE\\platform-tools"',
      '[Environment]::SetEnvironmentVariable("Path", $env:Path, "User")',
      'adb devices',
    ],
  },
  ios: {
    darwin: ['xcode-select --install（如未安装 Xcode）', 'open -a Simulator', 'xcrun simctl list devices booted'],
    linux: ['iOS 模拟器需要 macOS；真机测试请使用远程 Mac 或设备云'],
    windows: ['iOS 需要 macOS 或设备云（BrowserStack/Sauce Labs）'],
  },
  windows: {
    darwin: ['准备一台 Windows 执行机（VM/云主机）', '在 Windows 上安装 WinAppDriver 或 Appium', '把执行地址接入平台（阶段 6 后续）'],
    linux: ['同 macOS：需要 Windows 执行机'],
    windows: [
      '# 方式一：winget 安装 Appium（推荐，跨平台）',
      'winget install --id OpenJS.NodeJS.LTS -e',
      'npm i -g appium; appium driver install uiautomator2',
      '# 方式二：安装 WinAppDriver（管理员 PowerShell）',
      'Invoke-WebRequest -Uri https://github.com/microsoft/WinAppDriver/releases/download/v1.2.99/WinAppDriver.msi -OutFile $env:TEMP\\WinAppDriver.msi',
      'Start-Process msiexec.exe -ArgumentList "/i $env:TEMP\\WinAppDriver.msi /quiet" -Wait',
      '& "C:\\Program Files (x86)\\Windows Application Driver\\WinAppDriver.exe"',
    ],
  },
  macos: {
    darwin: ['系统自带 osascript/screencapture；首次自动化需在 系统设置→隐私与安全性 授权辅助功能/屏幕录制'],
    linux: ['macOS 应用测试需要一台 Mac 执行机'],
    windows: ['macOS 应用测试需要一台 Mac 执行机'],
  },
  appium: {
    darwin: [
      'npm i -g appium',
      'appium driver install uiautomator2 xcuitest',
      'appium --address 0.0.0.0 --port 4723',
      '在下方填 Appium 地址（如 http://127.0.0.1:4723）后点「重新检测」',
    ],
    linux: [
      'npm i -g appium',
      'appium driver install uiautomator2',
      'appium --address 0.0.0.0 --port 4723',
      '在下方填 Appium 地址后点「重新检测」',
    ],
    windows: [
      'winget install --id OpenJS.NodeJS.LTS -e',
      'npm i -g appium',
      'appium driver install uiautomator2',
      'appium --address 0.0.0.0 --port 4723',
      '在下方填 Appium 地址后点「重新检测」',
    ],
  },
};

export const DEFAULT_EXECUTOR_URL = 'http://127.0.0.1:8931';
export const DEFAULT_APPIUM_URL = 'http://127.0.0.1:4723';

/** 检查项：{name, ok, detail}，与 Django `_check()` 同构。 */
export interface EnvCheckRow {
  name: string;
  ok: boolean;
  detail: string;
}

/** 单平台行（instructions/docs/os 由 checkAll 统一补齐）。 */
export interface PlatformRow {
  platform: string;
  label: string;
  available: boolean;
  reason: string;
  checks: EnvCheckRow[];
  instructions: string[];
  docs: string[];
  os: string;
  /** 仅 appium 行：已安装驱动名（Django 同名字段）。 */
  drivers?: string;
}

export interface EnvCheckResult {
  generated_at: string;
  os: string;
  host_os: string;
  guide_overridden: boolean;
  appium_url: string;
  platforms: PlatformRow[];
  summary: { available: string[]; unavailable: string[] };
}

/** 命令执行结果：与 Django `_run()` 的 (returncode, stdout or stderr) 对齐。 */
export interface CommandResult {
  code: number;
  out: string;
}

/** 探针注入点：默认真实实现，校验脚本注入 fake。 */
export interface EnvProbes {
  /** 宿主平台，等价 Django 的 sys.platform（darwin/linux/win32）。 */
  platform: NodeJS.Platform;
  env(name: string): string | undefined;
  homedir(): string;
  /** 等价 shutil.which：返回绝对路径或 null。 */
  which(cmd: string): string | null;
  exists(p: string): boolean;
  /** 等价 subprocess.run：失败不抛，返回 code/out。 */
  run(cmd: string, args: string[], timeoutMs: number): CommandResult;
  /** HTTP GET 的 statusCode + 响应体（4xx/5xx 也返回，不抛）。 */
  httpGet(url: string, timeoutMs: number): Promise<{ status: number; body: string }>;
  /** TCP 连通性探测，成功 resolve。 */
  tcpConnect(host: string, port: number, timeoutMs: number): Promise<void>;
  now(): Date;
}

function errText(err: unknown): string {
  if (err instanceof Error) return err.message;
  return String(err);
}

function httpGetBody(url: string, timeoutMs: number): Promise<{ status: number; body: string }> {
  return new Promise<{ status: number; body: string }>((resolve, reject) => {
    let target: URL;
    try {
      target = new URL(url);
    } catch (err) {
      reject(err);
      return;
    }
    const mod = target.protocol === 'https:' ? https : http;
    const req = mod.request(target, { method: 'GET', timeout: timeoutMs }, (res) => {
      const status = res.statusCode || 0;
      const chunks: Buffer[] = [];
      res.on('data', (chunk: Buffer) => chunks.push(chunk));
      res.on('end', () => resolve({ status, body: Buffer.concat(chunks).toString('utf8') }));
      res.on('error', reject);
    });
    req.on('timeout', () => req.destroy(new Error(`timeout ${timeoutMs}ms`)));
    req.on('error', reject);
    req.end();
  });
}

function tcpProbe(host: string, port: number, timeoutMs: number): Promise<void> {
  return new Promise<void>((resolve, reject) => {
    const socket = net.createConnection({ host, port });
    const finish = (err?: Error): void => {
      socket.destroy();
      if (err) reject(err);
      else resolve();
    };
    socket.setTimeout(timeoutMs);
    socket.once('connect', () => finish());
    socket.once('timeout', () => finish(new Error(`timeout ${timeoutMs}ms`)));
    socket.once('error', (err) => finish(err));
  });
}

/** which 的兜底路径（等价 Django 只靠 PATH；这里额外照顾 /opt/homebrew 与 Windows）。 */
function fallbackPath(cmd: string, platform: NodeJS.Platform): string[] {
  const exe = platform === 'win32' ? `${cmd}.exe` : cmd;
  const dirs = platform === 'win32'
    ? [path.join(process.env['ProgramFiles'] || 'C:\\Program Files', cmd)]
    : ['/usr/bin', '/bin', '/usr/local/bin', '/opt/homebrew/bin', '/usr/sbin', '/sbin'];
  return dirs.map((dir) => path.join(dir, exe));
}

/** 默认真实探针（capability-audit 复用同一套探测，校验脚本可替换）。 */
export const defaultProbes: EnvProbes = {
  platform: process.platform,
  env: (name: string) => process.env[name],
  homedir: () => os.homedir(),
  exists: (p: string) => existsSync(p),
  which: (cmd: string): string | null => {
    try {
      const out = execFileSync('which', [cmd], {
        encoding: 'utf8',
        timeout: 3000,
        stdio: ['ignore', 'pipe', 'ignore'],
      }).trim();
      if (out) return out;
    } catch {
      /* 命令不存在或 which 不可用 → 走兜底目录 */
    }
    return fallbackPath(cmd, process.platform).find((candidate) => existsSync(candidate)) || null;
  },
  run: (cmd: string, args: string[], timeoutMs: number): CommandResult => {
    try {
      const out = execFileSync(cmd, args, {
        encoding: 'utf8',
        timeout: timeoutMs,
        stdio: ['ignore', 'pipe', 'pipe'],
      });
      return { code: 0, out: String(out).trim() };
    } catch (err) {
      const e = err as { code?: unknown; status?: unknown; stdout?: unknown; stderr?: unknown; signal?: unknown };
      if (e.code === 'ENOENT') return { code: 127, out: '命令不存在' };
      if (e.signal || e.code === 'ETIMEDOUT') return { code: 124, out: '超时' };
      const stdout = typeof e.stdout === 'string' ? e.stdout.trim() : '';
      const stderr = typeof e.stderr === 'string' ? e.stderr.trim() : '';
      const code = typeof e.status === 'number' ? e.status : 1;
      return { code, out: stdout || stderr };
    }
  },
  httpGet: (url: string, timeoutMs: number) => httpGetBody(url, timeoutMs),
  tcpConnect: (host: string, port: number, timeoutMs: number) => tcpProbe(host, port, timeoutMs),
  now: () => new Date(),
};

function check(name: string, ok: boolean, detail: string): EnvCheckRow {
  return { name, ok, detail };
}

/** Django `_os_key()`：darwin / windows / linux。 */
export function hostOsKey(platform: NodeJS.Platform): string {
  if (platform === 'darwin') return 'darwin';
  if (platform === 'win32') return 'windows';
  return 'linux';
}

function instructionsFor(platform: string, osKey: string): string[] {
  const table = INSTRUCTIONS[platform] || {};
  return table[osKey] || table['darwin'] || [];
}

async function executorRow(probes: EnvProbes): Promise<PlatformRow> {
  const url = probes.env('EXECUTOR_TS_URL') || DEFAULT_EXECUTOR_URL;
  let ok = false;
  let detail = `未连接（${url}）`;
  try {
    const { status } = await probes.httpGet(`${url.replace(/\/+$/, '')}/health`, 2000);
    // Django 用 urlopen：4xx/5xx 抛异常，只有 <400 才走 `ok = resp.status < 500`。
    ok = status < 400;
    detail = ok ? `HTTP ${status} · ${url}` : `连接失败：HTTP ${status}`;
  } catch (err) {
    detail = `连接失败：${errText(err)}`;
  }
  return {
    platform: 'executor',
    label: 'TS 执行服务（远程/本地）',
    available: ok,
    reason: ok ? '' : '执行服务未启动或地址不可达',
    checks: [check('执行服务 /health', ok, detail)],
    instructions: [],
    docs: [],
    os: '',
  };
}

function macosRow(probes: EnvProbes): PlatformRow {
  const checks = ['osascript', 'screencapture', 'open'].map((tool) => {
    const found = probes.which(tool);
    return check(tool, !!found, found || '未安装/不在 PATH');
  });
  const available = checks.every((row) => row.ok);
  return {
    platform: 'macos',
    label: 'macOS 桌面',
    available,
    reason: available ? '' : '缺少 osascript/screencapture（或不在 PATH）',
    checks,
    instructions: [],
    docs: [],
    os: '',
  };
}

function androidRow(probes: EnvProbes): PlatformRow {
  const adb = probes.which('adb') || [
    path.join(probes.homedir(), 'Library/Android/sdk/platform-tools/adb'),
    '/opt/homebrew/bin/adb',
  ].find((candidate) => probes.exists(candidate)) || null;

  const checks = [check('adb', !!adb, adb || '未安装（Android SDK platform-tools）')];
  let devices: string[] = [];
  if (adb) {
    const { out } = probes.run(adb, ['devices'], 10000);
    devices = out
      .split('\n')
      .slice(1)
      .filter((line) => line.trim().endsWith('device'))
      .map((line) => line.trim().split(/\s+/)[0])
      .filter((name) => !!name);
    checks.push(check('已连接设备/模拟器', devices.length > 0, devices.join('、') || '未发现 device 状态的设备'));
  }
  const available = !!adb && devices.length > 0;
  return {
    platform: 'android',
    label: 'Android 设备/模拟器',
    available,
    reason: available ? '' : (adb ? '没有已连接设备' : '缺少 adb'),
    checks,
    instructions: [],
    docs: [],
    os: '',
  };
}

function iosRow(probes: EnvProbes): PlatformRow {
  if (probes.platform !== 'darwin') {
    return {
      platform: 'ios',
      label: 'iOS 模拟器',
      available: false,
      reason: 'iOS 模拟器需要 macOS 执行机',
      checks: [check('macOS 主机', false, '当前不是 macOS')],
      instructions: [],
      docs: [],
      os: '',
    };
  }
  const xcrun = probes.which('xcrun');
  const checks = [check('xcrun', !!xcrun, xcrun || '未安装 Xcode Command Line Tools')];
  let booted: string[] = [];
  if (xcrun) {
    const { out } = probes.run(xcrun, ['simctl', 'list', 'devices', 'booted'], 15000);
    booted = out
      .split('\n')
      .filter((line) => line.includes('Booted'))
      .map((line) => line.split('(')[0].trim())
      .filter((name) => !!name);
    checks.push(check('已启动模拟器', booted.length > 0, booted.join('、') || '没有 Booted 设备（open -a Simulator）'));
  }
  const available = !!xcrun && booted.length > 0;
  return {
    platform: 'ios',
    label: 'iOS 模拟器',
    available,
    reason: available ? '' : (xcrun ? '没有已启动模拟器' : '缺少 xcrun'),
    checks,
    instructions: [],
    docs: [],
    os: '',
  };
}

/**
 * Windows 桌面：Django envcheck 恒判不可用（WinAppDriver「阶段 6 后续」）；
 * 这里补上 `WINAPPDRIVER_URL` 已配置时的 /status 探测（与 apps/executions/drivers.py::WindowsDriver 同口径），
 * 未配置时保持 Django 原文。
 */
async function windowsRow(probes: EnvProbes): Promise<PlatformRow> {
  const isWin = probes.platform === 'win32';
  const url = probes.env('WINAPPDRIVER_URL') || '';
  const checks = [check('Windows 执行机', isWin, isWin ? 'Windows' : '当前主机不是 Windows')];

  let winDriverOk = false;
  let winDriverDetail = '尚未接入（阶段 6 后续）';
  let statusFailed = '';
  if (url) {
    try {
      const { status } = await probes.httpGet(`${url.replace(/\/+$/, '')}/status`, 2000);
      winDriverOk = status < 500;
      winDriverDetail = winDriverOk ? `HTTP ${status} · ${url}` : `WinAppDriver /status HTTP ${status}`;
      if (!winDriverOk) statusFailed = winDriverDetail;
    } catch (err) {
      winDriverDetail = `WinAppDriver 不可达（${url}）：${errText(err).slice(0, 100)}`;
      statusFailed = winDriverDetail;
    }
  }
  checks.push(check('WinAppDriver', winDriverOk, winDriverDetail));

  let available = winDriverOk;
  let reason = '';
  if (available) {
    reason = '';
  } else if (statusFailed) {
    reason = statusFailed;
  } else if (!isWin && !url) {
    reason = '当前主机不是 Windows';
  } else if (!isWin) {
    reason = '当前主机不是 Windows；远程执行请设置 WINAPPDRIVER_URL';
  } else {
    reason = 'WinAppDriver 尚未接入';
  }
  // Django 恒不可用；只有真的连上 WinAppDriver 才算可用（此时上面的 reason 已清空）。
  if (!winDriverOk) available = false;
  return {
    platform: 'windows',
    label: 'Windows 桌面',
    available,
    reason,
    checks,
    instructions: [],
    docs: [],
    os: '',
  };
}

/** Django `_appium()` 的驱动名解析：value 为 dict 取 keys，为 list 取 name/字符串。 */
function driverNames(body: string): string[] {
  let data: any;
  try {
    data = JSON.parse(body || '{}');
  } catch {
    return [];
  }
  if (!data || typeof data !== 'object') return [];
  for (const key of ['value', 'drivers']) {
    const val = data[key];
    if (Array.isArray(val)) {
      return val
        .map((item: any) => (item && typeof item === 'object' ? String(item.name || '') : String(item)))
        .filter((name: string) => !!name);
    }
    if (val && typeof val === 'object') return Object.keys(val);
  }
  return [];
}

function appiumTarget(url: string): { host: string; port: number } {
  try {
    const parsed = new URL(url);
    return { host: parsed.hostname || '127.0.0.1', port: parsed.port ? Number(parsed.port) : 4723 };
  } catch {
    return { host: '127.0.0.1', port: 4723 };
  }
}

async function appiumRow(probes: EnvProbes, urlOverride: string): Promise<PlatformRow> {
  const url = urlOverride || probes.env('APPIUM_URL') || DEFAULT_APPIUM_URL;
  const { host, port } = appiumTarget(url);
  const base = url.replace(/\/+$/, '');

  let ok = false;
  let detail = `未连接（${url}）`;
  try {
    await probes.tcpConnect(host, port, 1500);
    ok = true;
    detail = `可连接 ${url}`;
  } catch (err) {
    detail = `连接失败：${errText(err)}`;
  }

  const checks = [check('Appium Server', ok, detail)];
  let drivers = '';
  if (ok) {
    // /status 只做信息补充，不影响连通性判定（旧版 Appium 可能没有）。
    try {
      const { status } = await probes.httpGet(`${base}/status`, 1000);
      checks.push(check('Appium /status', status < 500, `HTTP ${status} · ${base}/status`));
    } catch (err) {
      checks.push(check('Appium /status', true, `未提供 /status（旧版或未启用），不影响连通性：${errText(err).slice(0, 80)}`));
    }
    try {
      const { status, body } = await probes.httpGet(`${base}/appium/drivers`, 1000);
      if (status >= 400) throw new Error(`HTTP ${status}`);
      drivers = driverNames(body).join('、');
      checks.push(check('已安装驱动', true, drivers || 'Appium 未返回驱动列表'));
    } catch {
      checks.push(check('已安装驱动', true, '未提供 /appium/drivers（旧版或未启用），不影响连通性'));
    }
  }
  return {
    platform: 'appium',
    label: 'Appium（可选，统一移动/桌面）',
    available: ok,
    reason: ok ? '' : 'Appium 未运行（可选）',
    checks,
    drivers,
    instructions: [],
    docs: [],
    os: '',
  };
}

export interface CheckAllOptions {
  /** `?os=` 覆盖被指导的操作系统；只认 darwin/windows/linux。 */
  osOverride?: string;
  /** `?appium_url=` 覆盖 Appium 地址。 */
  appiumUrl?: string;
  /** 探针注入（默认真实探测；校验脚本用 fake）。 */
  probes?: EnvProbes;
}

/** Django `check_all(os_override, appium_url)` 的原生等价实现。 */
export async function checkAll(options: CheckAllOptions = {}): Promise<EnvCheckResult> {
  const probes = options.probes || defaultProbes;
  const osOverride = options.osOverride || '';
  const appiumUrl = options.appiumUrl || '';

  const [executor, macos, android, ios, windows, appium] = await Promise.all([
    executorRow(probes),
    Promise.resolve(macosRow(probes)),
    Promise.resolve(androidRow(probes)),
    Promise.resolve(iosRow(probes)),
    windowsRow(probes),
    appiumRow(probes, appiumUrl),
  ]);
  const rows = [executor, macos, android, ios, windows, appium];

  const hostOs = hostOsKey(probes.platform);
  const osKey = ['darwin', 'windows', 'linux'].includes(osOverride) ? osOverride : hostOs;
  for (const row of rows) {
    row.instructions = instructionsFor(row.platform, osKey);
    row.docs = DOC_LINKS[row.platform] || [];
    row.os = osKey;
  }

  return {
    generated_at: djangoIso(probes.now()),
    os: osKey,
    host_os: hostOs,
    guide_overridden: osKey !== hostOs,
    appium_url: appiumUrl || probes.env('APPIUM_URL') || DEFAULT_APPIUM_URL,
    platforms: rows,
    summary: {
      available: rows.filter((row) => row.available).map((row) => row.platform),
      unavailable: rows.filter((row) => !row.available).map((row) => row.platform),
    },
  };
}

/**
 * GET /api/projects/:projectId/environment-check 的服务层。
 * Django 视图先 `get_object_or_404(Project, id=...)`，这里保持一致（未知项目 404）。
 */
@Injectable()
export class EnvironmentCheckService {
  constructor(private readonly prisma: PrismaService) {}

  async check(
    projectId: number,
    query: { os?: string; appium_url?: string } = {},
    options: { probes?: EnvProbes } = {},
  ): Promise<EnvCheckResult> {
    const project = await this.prisma.project.findUnique({
      where: { id: projectId },
      select: { id: true },
    });
    if (!project) throw notFound();
    return checkAll({
      osOverride: query.os || '',
      appiumUrl: query.appium_url || '',
      probes: options.probes,
    });
  }
}
