#!/usr/bin/env node
/**
 * 环境自检契约自检：不连数据库、不真探本机，用 fake 探针注入 checkAll，
 * 逐键比对 Django `apps/executions/envcheck.py::check_all` 的输出结构，
 * 并断言 OS 覆盖、Appium URL 生效、不可用必带 reason。
 *
 * 用法（先构建，脚本只跑编译产物，不引入 ts-node）：
 *   cd api && npm run build && node scripts/check-environment.js
 *
 * 退出码：0 = 全部断言通过；1 = 有失败；2 = 缺少编译产物 / 运行异常。
 */
'use strict';
require('reflect-metadata');

const path = require('path');
const fs = require('fs');

const DIST = path.join(__dirname, '..', 'dist', 'insights', 'environment-check.js');
if (!fs.existsSync(DIST)) {
  console.error(`[check-environment] 缺少编译产物 ${DIST}\n先执行：cd api && npm run build`);
  process.exit(2);
}

const { checkAll, EnvironmentCheckService, hostOsKey } = require(DIST);

// ---------------- 断言工具 ----------------
let total = 0;
let failures = 0;

function check(name, cond, actual) {
  total += 1;
  if (cond) {
    console.log(`  ok   ${name}`);
  } else {
    failures += 1;
    console.log(`  FAIL ${name}${actual === undefined ? '' : ` → ${JSON.stringify(actual)}`}`);
  }
}

function keysOf(obj) {
  return Object.keys(obj || {}).sort().join(',');
}

function sameKeys(label, obj, expected) {
  const actual = keysOf(obj);
  const want = [...expected].sort().join(',');
  check(`${label} 键集合 = ${want}`, actual === want, actual);
}

/** 深比较（数组/原始值）。 */
function eq(a, b) {
  return JSON.stringify(a) === JSON.stringify(b);
}

// ---------------- fake 探针 ----------------
const FIXED_NOW = new Date('2026-11-21T04:00:00Z');

/**
 * @param {object} opts platform/which/exists/run/http/tcp/env/now
 * @returns {{probes: object, calls: {http: Array, tcp: Array, run: Array, which: string[]}}}
 */
function makeProbes(opts = {}) {
  const {
    platform = 'darwin',
    which = () => null,
    exists = () => false,
    run = null,
    http = null,
    tcp = null,
    env = {},
    now = () => FIXED_NOW,
  } = opts;
  const calls = { http: [], tcp: [], run: [], which: [] };
  const probes = {
    platform,
    env: (name) => env[name],
    homedir: () => '/Users/tester',
    which: (cmd) => {
      calls.which.push(cmd);
      return which(cmd);
    },
    exists: (p) => exists(p),
    run: (cmd, args, timeoutMs) => {
      calls.run.push({ cmd, args, timeoutMs });
      return run ? run(cmd, args) : { code: 0, out: '' };
    },
    httpGet: async (url, timeoutMs) => {
      calls.http.push({ url, timeoutMs });
      if (!http) throw new Error('connect ECONNREFUSED 127.0.0.1:1');
      return http(url, timeoutMs);
    },
    tcpConnect: async (host, port, timeoutMs) => {
      calls.tcp.push({ host, port, timeoutMs });
      if (!tcp) throw new Error('connect ECONNREFUSED');
      return tcp(host, port);
    },
    now,
  };
  return { probes, calls };
}

/** 全不可达/全未安装的裸机现场（darwin）。 */
function bareProbes(extra = {}) {
  return makeProbes(extra);
}

// 与 Django 逐字一致的静态表（只用于断言，脚本不复制实现逻辑）
const DJANGO_DOCS = {
  executor: [],
  macos: [],
  android: ['https://developer.android.com/tools/adb'],
  ios: ['https://developer.apple.com/documentation/xcode/simulator'],
  windows: ['https://github.com/microsoft/WinAppDriver'],
  appium: ['https://appium.io/docs/en/latest/quickstart/'],
};
const TOP_KEYS = ['generated_at', 'os', 'host_os', 'guide_overridden', 'appium_url', 'platforms', 'summary'];
const ROW_KEYS = ['platform', 'label', 'available', 'reason', 'checks', 'instructions', 'docs', 'os'];
const ROW_KEYS_APPIUM = ['platform', 'label', 'available', 'reason', 'checks', 'drivers', 'instructions', 'docs', 'os'];
const PLATFORM_ORDER = ['executor', 'macos', 'android', 'ios', 'windows', 'appium'];

(async () => {
  // ---------- 1. 裸机结构 ----------
  console.log('\n[1] 裸机（darwin / 全不可达）结构契约');
  const bare = bareProbes();
  const res = await checkAll({ probes: bare.probes });

  sameKeys('顶层', res, TOP_KEYS);
  sameKeys('summary', res.summary, ['available', 'unavailable']);
  check('platforms 顺序 = executor/macos/android/ios/windows/appium',
    eq(res.platforms.map((r) => r.platform), PLATFORM_ORDER), res.platforms.map((r) => r.platform));
  check('platforms 共 6 项', res.platforms.length === 6, res.platforms.length);
  for (const row of res.platforms) {
    sameKeys(`${row.platform} 行`, row, row.platform === 'appium' ? ROW_KEYS_APPIUM : ROW_KEYS);
    for (const item of row.checks) sameKeys(`${row.platform}.checks[${item.name}]`, item, ['name', 'ok', 'detail']);
    if (row.available) check(`${row.platform}: 可用必须 reason 为空串`, row.reason === '', row.reason);
    else check(`${row.platform}: 不可用必须给 reason`, typeof row.reason === 'string' && row.reason.length > 0, row.reason);
  }
  check('darwin 主机 → host_os = darwin', res.host_os === 'darwin', res.host_os);
  check('无 ?os= → os = host_os', res.os === 'darwin', res.os);
  check('无 ?os= → guide_overridden = false', res.guide_overridden === false);
  check('generated_at 为 Django isoformat',
    res.generated_at === '2026-11-21T04:00:00+00:00', res.generated_at);
  check('默认 appium_url = http://127.0.0.1:4723', res.appium_url === 'http://127.0.0.1:4723', res.appium_url);
  check('summary.available 为空', eq(res.summary.available, []), res.summary.available);
  check('summary.unavailable = 六项',
    eq(res.summary.unavailable, PLATFORM_ORDER), res.summary.unavailable);
  check('summary 与各平台 available 自洽',
    res.summary.available.length + res.summary.unavailable.length === res.platforms.length);

  const [executor, macos, android, ios, win, appium] = res.platforms;
  check('executor label', executor.label === 'TS 执行服务（远程/本地）', executor.label);
  check('executor checks 1 项', executor.checks.length === 1, executor.checks.length);
  check('executor 未配置 → 打默认 /health',
    bare.calls.http.some((c) => c.url === 'http://127.0.0.1:8931/health'),
    bare.calls.http.map((c) => c.url));
  check('executor /health 超时 2000ms',
    bare.calls.http.every((c) => c.url.includes('/health') === false || c.timeoutMs === 2000),
    bare.calls.http);
  check('executor 不可达 → detail 以「连接失败：」开头',
    executor.checks[0].detail.startsWith('连接失败：'), executor.checks[0].detail);
  check('executor 不可达 → reason = 执行服务未启动或地址不可达',
    executor.reason === '执行服务未启动或地址不可达', executor.reason);

  check('macos 检查 osascript/screencapture/open 三项',
    eq(macos.checks.map((c) => c.name), ['osascript', 'screencapture', 'open']), macos.checks.map((c) => c.name));
  check('macos 缺失 detail = 未安装/不在 PATH',
    macos.checks.every((c) => c.detail === '未安装/不在 PATH'));
  check('macos label', macos.label === 'macOS 桌面', macos.label);

  check('android 无 adb → 只有 1 项检查', android.checks.length === 1, android.checks.length);
  check('android 无 adb → reason = 缺少 adb', android.reason === '缺少 adb', android.reason);
  check('android label', android.label === 'Android 设备/模拟器', android.label);

  check('ios(darwin, 无 xcrun) → 1 项检查', ios.checks.length === 1, ios.checks.length);
  check('ios 无 xcrun → reason = 缺少 xcrun', ios.reason === '缺少 xcrun', ios.reason);

  check('windows 检查 2 项（执行机 + WinAppDriver）',
    eq(win.checks.map((c) => c.name), ['Windows 执行机', 'WinAppDriver']), win.checks.map((c) => c.name));
  check('windows 非 win32 无 URL → reason = 当前主机不是 Windows',
    win.reason === '当前主机不是 Windows', win.reason);
  check('windows WinAppDriver 未配置 → 尚未接入（阶段 6 后续）',
    win.checks[1].detail === '尚未接入（阶段 6 后续）', win.checks[1].detail);
  check('windows available 恒 false（裸机）', win.available === false);

  check('appium 不可达 → reason = Appium 未运行（可选）', appium.reason === 'Appium 未运行（可选）', appium.reason);
  check('appium 不可达 → checks 仅 Appium Server',
    eq(appium.checks.map((c) => c.name), ['Appium Server']), appium.checks.map((c) => c.name));
  check('appium 默认探测 127.0.0.1:4723',
    eq(bare.calls.tcp, [{ host: '127.0.0.1', port: 4723, timeoutMs: 1500 }]), bare.calls.tcp);
  check('appium drivers 空串', appium.drivers === '', appium.drivers);
  check('appium label', appium.label === 'Appium（可选，统一移动/桌面）', appium.label);

  for (const row of res.platforms) {
    check(`${row.platform}.docs 与 Django 一致`, eq(row.docs, DJANGO_DOCS[row.platform]), row.docs);
    check(`${row.platform}.instructions 非空（darwin 兜底）`, Array.isArray(row.instructions) && row.instructions.length > 0);
    check(`${row.platform}.os = darwin`, row.os === 'darwin', row.os);
  }
  check('android darwin 指令含 brew cask',
    android.instructions[0] === 'brew install --cask android-platform-tools', android.instructions[0]);

  // ---------- 2. OS 覆盖 ----------
  console.log('\n[2] ?os= 覆盖');
  const ov = bareProbes();
  const winGuide = await checkAll({ probes: ov.probes, osOverride: 'windows' });
  check('?os=windows → os = windows', winGuide.os === 'windows', winGuide.os);
  check('?os=windows → host_os 仍为 darwin', winGuide.host_os === 'darwin', winGuide.host_os);
  check('?os=windows → guide_overridden = true', winGuide.guide_overridden === true);
  check('?os=windows → 每行 os 都是 windows', winGuide.platforms.every((r) => r.os === 'windows'));
  check('?os=windows → android 指令给 winget 可复制命令',
    winGuide.platforms[2].instructions[0] === 'winget install --id Google.PlatformTools -e',
    winGuide.platforms[2].instructions[0]);
  check('?os=windows → windows 行指令为 PowerShell 多行',
    winGuide.platforms[4].instructions.length === 7, winGuide.platforms[4].instructions);
  check('?os=windows → ios 指令给设备云说明',
    winGuide.platforms[3].instructions[0] === 'iOS 需要 macOS 或设备云（BrowserStack/Sauce Labs）',
    winGuide.platforms[3].instructions[0]);

  const linuxGuide = await checkAll({ probes: bareProbes().probes, osOverride: 'linux' });
  check('?os=linux → os = linux 且 guide_overridden = true',
    linuxGuide.os === 'linux' && linuxGuide.guide_overridden === true, linuxGuide.os);
  check('?os=linux → android 指令为 apt', eq(linuxGuide.platforms[2].instructions,
    ['sudo apt install android-tools-adb', 'adb devices']), linuxGuide.platforms[2].instructions);

  const badGuide = await checkAll({ probes: bareProbes().probes, osOverride: 'beos' });
  check('未知 ?os= 回落到 host_os', badGuide.os === 'darwin', badGuide.os);
  check('未知 ?os= → guide_overridden = false', badGuide.guide_overridden === false);

  check('hostOsKey(darwin/linux/win32) = darwin/linux/windows',
    hostOsKey('darwin') === 'darwin' && hostOsKey('linux') === 'linux' && hostOsKey('win32') === 'windows',
    [hostOsKey('darwin'), hostOsKey('linux'), hostOsKey('win32')]);

  // ---------- 3. Appium URL ----------
  console.log('\n[3] Appium 地址生效');
  const app = bareProbes({
    tcp: async () => undefined,
    http: async (url) => {
      if (url.endsWith('/status')) return { status: 200, body: '{"value":{"ready":true}}' };
      if (url.endsWith('/appium/drivers')) {
        return { status: 200, body: JSON.stringify({ value: { uiautomator2: {}, xcuitest: {} } }) };
      }
      throw new Error(`unexpected ${url}`);
    },
  });
  const appRes = await checkAll({ probes: app.probes, appiumUrl: 'http://10.1.2.3:9999' });
  const appRow = appRes.platforms[5];
  check('?appium_url= 回显', appRes.appium_url === 'http://10.1.2.3:9999', appRes.appium_url);
  check('?appium_url= 生效 → 探测 10.1.2.3:9999',
    eq(app.calls.tcp, [{ host: '10.1.2.3', port: 9999, timeoutMs: 1500 }]), app.calls.tcp);
  check('可连接 → available = true 且 reason 空', appRow.available === true && appRow.reason === '', appRow.reason);
  check('可连接 → detail = 可连接 + url', appRow.checks[0].detail === '可连接 http://10.1.2.3:9999', appRow.checks[0].detail);
  check('已探测 /status', app.calls.http.some((c) => c.url === 'http://10.1.2.3:9999/status'), app.calls.http.map((c) => c.url));
  check('checks = Server + /status + 驱动',
    eq(appRow.checks.map((c) => c.name), ['Appium Server', 'Appium /status', '已安装驱动']), appRow.checks.map((c) => c.name));
  check('/status 检查 HTTP 200', appRow.checks[1].ok === true && appRow.checks[1].detail.includes('HTTP 200'), appRow.checks[1].detail);
  check('驱动名解析 value keys', appRow.drivers === 'uiautomator2、xcuitest', appRow.drivers);
  check('驱动检查 ok 且带名字', appRow.checks[2].ok === true && appRow.checks[2].detail === 'uiautomator2、xcuitest', appRow.checks[2].detail);

  const envApp = bareProbes({ env: { APPIUM_URL: 'http://127.0.0.1:4799' } });
  const envAppRes = await checkAll({ probes: envApp.probes });
  check('APPIUM_URL 环境变量生效 → appium_url 回显',
    envAppRes.appium_url === 'http://127.0.0.1:4799', envAppRes.appium_url);
  check('APPIUM_URL 环境变量生效 → 探测端口 4799',
    envApp.calls.tcp.length === 1 && envApp.calls.tcp[0].port === 4799, envApp.calls.tcp);

  const noStatus = bareProbes({
    tcp: async () => undefined,
    http: async () => { throw new Error('socket hang up'); },
  });
  const noStatusRes = await checkAll({ probes: noStatus.probes });
  const noStatusRow = noStatusRes.platforms[5];
  check('旧版 Appium 无 /status → 仍 available（连通性优先）', noStatusRow.available === true);
  check('旧版 Appium 无 /status → 检查项 ok=true 且说明不影响连通性',
    noStatusRow.checks[1].ok === true && noStatusRow.checks[1].detail.includes('不影响连通性'), noStatusRow.checks[1].detail);
  check('无 /appium/drivers → 驱动检查 ok=true 兜底说明',
    noStatusRow.checks[2].ok === true && noStatusRow.checks[2].detail === '未提供 /appium/drivers（旧版或未启用），不影响连通性',
    noStatusRow.checks[2].detail);

  const trailing = bareProbes({
    tcp: async () => undefined,
    http: async () => ({ status: 200, body: '{}' }),
  });
  await checkAll({ probes: trailing.probes, appiumUrl: 'http://127.0.0.1:4723/' });
  check('appium_url 末尾斜杠 → /status 不出现双斜杠',
    trailing.calls.http.some((c) => c.url === 'http://127.0.0.1:4723/status'), trailing.calls.http.map((c) => c.url));

  // ---------- 4. executor / adb / ios / windows 探测 ----------
  console.log('\n[4] 本机能力探测细节');
  const exOk = bareProbes({
    env: { EXECUTOR_TS_URL: 'http://127.0.0.1:9999' },
    http: async () => ({ status: 200, body: 'ok' }),
  });
  const exOkRes = await checkAll({ probes: exOk.probes });
  check('EXECUTOR_TS_URL 生效', exOk.calls.http.some((c) => c.url === 'http://127.0.0.1:9999/health'),
    exOk.calls.http.map((c) => c.url));
  check('执行服务 200 → available 且 reason 空',
    exOkRes.platforms[0].available === true && exOkRes.platforms[0].reason === '');
  check('执行服务 200 → detail = HTTP 200 · url',
    exOkRes.platforms[0].checks[0].detail === 'HTTP 200 · http://127.0.0.1:9999', exOkRes.platforms[0].checks[0].detail);

  const ex503 = bareProbes({ http: async () => ({ status: 503, body: '' }) });
  const ex503Res = await checkAll({ probes: ex503.probes });
  check('执行服务 503 → 不可用且 detail = 连接失败：HTTP 503',
    ex503Res.platforms[0].available === false
      && ex503Res.platforms[0].checks[0].detail === '连接失败：HTTP 503',
    ex503Res.platforms[0].checks[0].detail);

  const adbProbes = bareProbes({
    which: (cmd) => (cmd === 'adb' ? '/opt/homebrew/bin/adb' : null),
    run: () => ({ code: 0, out: 'List of devices attached\nemulator-5554\tdevice\nR58M\tunauthorized\n' }),
  });
  const adbRes = await checkAll({ probes: adbProbes.probes });
  const adbRow = adbRes.platforms[2];
  check('adb devices 解析 device 行（忽略 unauthorized）',
    adbRow.available === true && adbRow.checks[1].detail === 'emulator-5554', adbRow.checks[1].detail);
  check('adb 有设备 → reason 空', adbRow.reason === '', adbRow.reason);
  check('adb devices 超时 10000ms',
    adbProbes.calls.run.length === 1 && adbProbes.calls.run[0].timeoutMs === 10000, adbProbes.calls.run);

  const adbNone = bareProbes({
    which: (cmd) => (cmd === 'adb' ? '/usr/bin/adb' : null),
    run: () => ({ code: 0, out: 'List of devices attached\n' }),
  });
  const adbNoneRes = await checkAll({ probes: adbNone.probes });
  check('adb 在但无设备 → reason = 没有已连接设备',
    adbNoneRes.platforms[2].available === false && adbNoneRes.platforms[2].reason === '没有已连接设备',
    adbNoneRes.platforms[2].reason);

  const adbSdk = bareProbes({
    which: () => null,
    exists: (p) => p === '/Users/tester/Library/Android/sdk/platform-tools/adb',
    run: () => ({ code: 0, out: 'List of devices attached\nPixel_7\tdevice\n' }),
  });
  const adbSdkRes = await checkAll({ probes: adbSdk.probes });
  check('PATH 无 adb → 回落 ~/Library/Android/sdk/platform-tools/adb',
    adbSdkRes.platforms[2].checks[0].detail === '/Users/tester/Library/Android/sdk/platform-tools/adb',
    adbSdkRes.platforms[2].checks[0].detail);
  check('SDK adb 可解析设备 → available', adbSdkRes.platforms[2].available === true);

  const iosProbes = bareProbes({
    which: (cmd) => (cmd === 'xcrun' ? '/usr/bin/xcrun' : null),
    run: () => ({ code: 0, out: '== Devices ==\n-- iOS 17.5 --\n    iPhone 15 (ABC-123) (Booted)\n    iPad Air (DEF-456) (Shutdown)\n' }),
  });
  const iosRes = await checkAll({ probes: iosProbes.probes });
  const iosRow = iosRes.platforms[3];
  check('simctl booted 只解析 Booted 行', iosRow.available === true && iosRow.checks[1].detail === 'iPhone 15', iosRow.checks[1].detail);
  check('ios reason 空', iosRow.reason === '', iosRow.reason);
  check('simctl 超时 15000ms',
    iosProbes.calls.run.length === 1 && iosProbes.calls.run[0].timeoutMs === 15000, iosProbes.calls.run);

  const iosLinux = bareProbes({ platform: 'linux', which: (cmd) => (cmd === 'xcrun' ? '/usr/bin/xcrun' : null) });
  const iosLinuxRes = await checkAll({ probes: iosLinux.probes });
  const iosLinuxRow = iosLinuxRes.platforms[3];
  check('linux 主机 → ios 不可用且 reason = iOS 模拟器需要 macOS 执行机',
    iosLinuxRow.available === false && iosLinuxRow.reason === 'iOS 模拟器需要 macOS 执行机', iosLinuxRow.reason);
  check('linux 主机 → ios 只报 macOS 主机检查',
    eq(iosLinuxRow.checks.map((c) => c.name), ['macOS 主机']), iosLinuxRow.checks.map((c) => c.name));
  check('linux 主机 → host_os = linux 且 os = linux', iosLinuxRes.host_os === 'linux' && iosLinuxRes.os === 'linux');

  const macOk = bareProbes({ which: (cmd) => `/usr/bin/${cmd}` });
  const macOkRes = await checkAll({ probes: macOk.probes });
  check('macos 三件套齐全 → available 且 reason 空',
    macOkRes.platforms[1].available === true && macOkRes.platforms[1].reason === '',
    macOkRes.platforms[1].reason);
  check('macos 检查 detail 为绝对路径',
    macOkRes.platforms[1].checks[0].detail === '/usr/bin/osascript', macOkRes.platforms[1].checks[0].detail);

  const winUrl = bareProbes({
    env: { WINAPPDRIVER_URL: 'http://10.0.0.5:4723' },
    http: async (url) => (url === 'http://10.0.0.5:4723/status'
      ? { status: 200, body: '{"value":{"ready":true}}' }
      : (() => { throw new Error('unexpected'); })()),
  });
  const winUrlRes = await checkAll({ probes: winUrl.probes });
  const winUrlRow = winUrlRes.platforms[4];
  check('配置 WINAPPDRIVER_URL 且 /status 200 → available 且 reason 空',
    winUrlRow.available === true && winUrlRow.reason === '', winUrlRow.reason);
  check('WinAppDriver detail = HTTP 200 · url',
    winUrlRow.checks[1].detail === 'HTTP 200 · http://10.0.0.5:4723', winUrlRow.checks[1].detail);

  const winBad = bareProbes({ env: { WINAPPDRIVER_URL: 'http://127.0.0.1:1' } });
  const winBadRes = await checkAll({ probes: winBad.probes });
  check('WINAPPDRIVER_URL 不可达 → 不可用且 reason 带「不可达」',
    winBadRes.platforms[4].available === false && winBadRes.platforms[4].reason.startsWith('WinAppDriver 不可达'),
    winBadRes.platforms[4].reason);

  const winHost = bareProbes({ platform: 'win32' });
  const winHostRes = await checkAll({ probes: winHost.probes });
  check('win32 主机无 URL → Windows 执行机 ok、reason = WinAppDriver 尚未接入',
    winHostRes.platforms[4].checks[0].ok === true && winHostRes.platforms[4].reason === 'WinAppDriver 尚未接入',
    winHostRes.platforms[4].reason);

  // ---------- 5. 服务层（路由 → 项目校验 → checkAll） ----------
  console.log('\n[5] EnvironmentCheckService');
  const fakePrisma = (project) => ({ project: { findUnique: async () => project } });
  const missing = new EnvironmentCheckService(fakePrisma(null));
  let status404 = 0;
  try {
    await missing.check(999, {});
  } catch (err) {
    status404 = err && err.getStatus ? err.getStatus() : -1;
  }
  check('未知项目 → 404', status404 === 404, status404);

  const svcProbes = bareProbes({ http: async () => ({ status: 200, body: 'ok' }), tcp: async () => undefined });
  const svc = new EnvironmentCheckService(fakePrisma({ id: 7 }));
  const svcRes = await svc.check(7, { os: 'linux', appium_url: 'http://127.0.0.1:4830' }, { probes: svcProbes.probes });
  check('服务层透传 ?os=', svcRes.os === 'linux' && svcRes.guide_overridden === true, svcRes.os);
  check('服务层透传 ?appium_url=', svcRes.appium_url === 'http://127.0.0.1:4830', svcRes.appium_url);
  check('服务层使用注入探针', svcProbes.calls.tcp[0].port === 4830, svcProbes.calls.tcp);

  // ---------- 6. 路由接线（编译产物静态检查） ----------
  console.log('\n[6] 路由接线');
  const controllerJs = fs.readFileSync(path.join(__dirname, '..', 'dist', 'insights', 'insights.controller.js'), 'utf8');
  check('insights 控制器注册 environment-check', controllerJs.includes('environment-check'));
  check('控制器参数带 os / appium_url', controllerJs.includes("'os'") && controllerJs.includes("'appium_url'"));
  const parityJs = fs.readFileSync(path.join(__dirname, '..', 'dist', 'parity', 'parity.controller.js'), 'utf8');
  check('parity 代理已删除 environment-check 路由', !parityJs.includes('environment-check'),
    parityJs.includes('environment-check') ? '仍存在' : undefined);

  console.log(`\n[check-environment] ${total} 项断言，${failures === 0 ? '全部通过' : `${failures} 项失败`}`);
  process.exit(failures === 0 ? 0 : 1);
})().catch((err) => {
  console.error('[check-environment] 运行异常：', err);
  process.exit(2);
});
