#!/usr/bin/env node
/**
 * 能力自评契约自检：不连数据库、不真探本机。
 *   - 用 fake Prisma（project / projectKnowledge）注入 InsightsService 验证路由层行为；
 *   - 用 fake 探针注入 buildCapabilityAudit 验证执行能力/环境探测的各分支文案。
 *
 * 对应 Django 口径：apps/projects/audit.py::audit
 *   （知识资产 5 行、执行能力 4 行、适配矩阵 N 行、质量闭环 2 行、执行环境 1 行）
 *
 * 用法（先构建，脚本只跑编译产物，不引入 ts-node）：
 *   cd api && npm run build && node scripts/check-capability-audit.js
 *
 * 退出码：0 = 全部断言通过；1 = 有失败；2 = 缺少编译产物 / 运行异常。
 */
'use strict';
require('reflect-metadata');

const path = require('path');
const fs = require('fs');

const DIST = path.join(__dirname, '..', 'dist', 'insights', 'capability-audit.js');
const DIST_SERVICE = path.join(__dirname, '..', 'dist', 'insights', 'insights.service.js');
if (!fs.existsSync(DIST) || !fs.existsSync(DIST_SERVICE)) {
  console.error(`[check-capability-audit] 缺少编译产物（${DIST}）\n先执行：cd api && npm run build`);
  process.exit(2);
}

const { buildCapabilityAudit, evaluateCapabilities } = require(DIST);
const { InsightsService } = require(DIST_SERVICE);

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

function eq(a, b) {
  return JSON.stringify(a) === JSON.stringify(b);
}

const NOW = new Date('2026-11-21T04:00:00Z');

// ---------------- fake Prisma ----------------
const PROJECT = { id: 1, key: 'DEMO', name: '演示项目', owner: { id: 1, username: 'steven' } };

function makeDb(knowledge) {
  return {
    project: {
      findUnique: async (args) => (args && args.where && args.where.id === 1 ? PROJECT : null),
    },
    projectKnowledge: {
      findUnique: async (args) =>
        (args && args.where && args.where.projectId === 1 ? knowledge : null),
    },
  };
}

// ---------------- fake 探针 ----------------
function makeProbes(opts = {}) {
  const {
    platform = 'darwin',
    which = () => null,
    exists = () => false,
    run = null,
    http = null,
    tcp = null,
    env = {},
  } = opts;
  const calls = { http: [], tcp: [], run: [], which: [] };
  return {
    calls,
    probes: {
      platform,
      env: (name) => env[name],
      homedir: () => '/Users/tester',
      which: (cmd) => {
        calls.which.push(cmd);
        return which(cmd);
      },
      exists: (p) => exists(p),
      run: (cmd, args) => {
        calls.run.push({ cmd, args });
        return run ? run(cmd, args) : { code: 0, out: '' };
      },
      httpGet: async (url, timeoutMs) => {
        calls.http.push({ url, timeoutMs });
        if (!http) throw new Error('connect ECONNREFUSED 127.0.0.1:1');
        return http(url, timeoutMs);
      },
      tcpConnect: async (host, port) => {
        calls.tcp.push({ host, port });
        if (!tcp) throw new Error('connect ECONNREFUSED');
        return tcp(host, port);
      },
      now: () => NOW,
    },
  };
}

/** 全不可达的裸机现场。 */
function bareProbes() {
  return makeProbes();
}

/** 全就绪的现场：executor/macos/android/ios/appium 都可用。 */
function readyProbes() {
  return makeProbes({
    which: (cmd) =>
      ({
        osascript: '/usr/bin/osascript',
        screencapture: '/usr/sbin/screencapture',
        open: '/usr/bin/open',
        adb: '/opt/homebrew/bin/adb',
        xcrun: '/usr/bin/xcrun',
      }[cmd] || null),
    run: (cmd, args) => {
      if (cmd === 'adb') return { code: 0, out: 'List of devices attached\nemulator-5554\tdevice\n' };
      if (cmd === 'xcrun') return { code: 0, out: '    iPhone 15 (A1B2) (Booted)\n' };
      return { code: 0, out: '' };
    },
    http: async (url) => {
      if (url.endsWith('/health')) return { status: 200, body: '{"ok":true}' };
      if (url.endsWith('/status')) return { status: 200, body: '{"value":{"ready":true}}' };
      if (url.endsWith('/appium/drivers')) return { status: 200, body: '{"value":{"uiautomator2":{}}}' };
      return { status: 404, body: '' };
    },
    tcp: async () => undefined,
  });
}

// ---------------- 固定知识快照 ----------------
const SECTIONS = {
  requirements: [{ code: 'REQ-1' }],
  apis: [{ method: 'GET', path: '/x' }, { method: 'POST', path: '/y' }],
  data_model: [{ name: 't', columns: [{ name: 'id', type: 'int' }] }],
  code_map: { files: 12 },
  elements: { element_count: 0, page_count: 0 },
  sources: { schema_from: 'code' },
  history: { testcases: 3, executions: 5 },
  stack_profile: { capabilities: { database: [{ tech: 'sqlite' }] }, platforms: ['api'] },
  capability_matrix: {
    supported: [
      { capability: 'database', capability_label: '数据库', tech: 'sqlite', adapter: 'dbcheck.sqlite', scope: 'prod' },
    ],
    gaps: [
      { capability: 'queue', capability_label: '消息队列', tech: 'kafka', adapter: '', scope: 'prod' },
      // 执行层已覆盖的平台：必须跳过，不重复报缺口
      { capability: 'platform', capability_label: '运行平台', tech: 'android', adapter: '', scope: 'prod' },
      { capability: 'platform', capability_label: '运行平台', tech: 'desktop', adapter: '', scope: 'prod' },
    ],
  },
};

function knowledgeOf(sections, createdAt = new Date('2026-11-20T08:30:00Z')) {
  return { id: 9, projectId: 1, version: 4, status: 'ready', sections, sources: {}, createdAt };
}

const TOP_KEYS_WITH_KNOWLEDGE = ['has_knowledge', 'rows', 'summary', 'next_actions', 'built_at', 'note'];
const TOP_KEYS_EMPTY = ['has_knowledge', 'rows', 'summary', 'next_actions', 'note'];
const ROW_KEYS = ['area', 'name', 'status', 'status_label', 'detail', 'next_action', 'evidence'];
const ROWS_BY_NAME = (rows) => Object.fromEntries(rows.map((r) => [r.name, r]));

(async () => {
  // ---------- 1. 无知识库 ----------
  console.log('\n[1] 无知识库（Django 同分支）');
  const emptyService = new InsightsService(makeDb(null));
  const empty = await emptyService.capabilityAudit(1);

  sameKeys('顶层', empty, TOP_KEYS_EMPTY);
  check('has_knowledge = false', empty.has_knowledge === false, empty.has_knowledge);
  check('rows = []', eq(empty.rows, []), empty.rows);
  sameKeys('summary', empty.summary, ['supported', 'partial', 'missing', 'total']);
  check('summary 全 0', eq(empty.summary, { supported: 0, partial: 0, missing: 0, total: 0 }), empty.summary);
  check('无知识库分支不给 score（Django 无该键）', empty.summary.score === undefined, empty.summary.score);
  check('无知识库分支不给 built_at（Django 无该键）', empty.built_at === undefined, empty.built_at);
  check('next_actions 提示先建知识库',
    empty.next_actions.length === 1 && empty.next_actions[0].includes('项目知识库'), empty.next_actions);
  check('note = 尚未构建知识库，无法自评', empty.note === '尚未构建知识库，无法自评', empty.note);

  // ---------- 2. 全就绪 ----------
  console.log('\n[2] 有知识库 + 全就绪探针');
  const readyService = new InsightsService(makeDb(knowledgeOf(SECTIONS)));
  const ready = await readyService.capabilityAudit(1);

  sameKeys('顶层', ready, TOP_KEYS_WITH_KNOWLEDGE);
  check('has_knowledge = true', ready.has_knowledge === true);
  check('note = 空串', ready.note === '', ready.note);
  check('built_at = Django isoformat（+00:00）',
    ready.built_at === '2026-11-20T08:30:00+00:00', ready.built_at);
  for (const row of ready.rows) sameKeys(`行「${row.name}」`, row, ROW_KEYS);
  check('area 取值只有五个区',
    eq([...new Set(ready.rows.map((r) => r.area))],
      ['知识资产', '执行能力', '适配能力', '质量闭环', '执行环境']),
    [...new Set(ready.rows.map((r) => r.area))]);

  const byName = ROWS_BY_NAME(ready.rows);
  check('知识资产 · 需求 supported / 1 条',
    byName['需求'].status === 'supported' && byName['需求'].detail === '1 条', byName['需求']);
  check('知识资产 · 接口 supported / 2 个',
    byName['接口'].status === 'supported' && byName['接口'].detail === '2 个', byName['接口']);
  check('知识资产 · 数据模型 supported / 1 张表',
    byName['数据模型'].status === 'supported' && byName['数据模型'].detail === '1 张表', byName['数据模型']);
  check('知识资产 · 数据模型 evidence.source = code',
    eq(byName['数据模型'].evidence, { source: 'code' }), byName['数据模型'].evidence);
  check('知识资产 · 代码地图 supported / 12 个文件',
    byName['代码地图'].status === 'supported' && byName['代码地图'].detail === '12 个文件', byName['代码地图']);
  check('知识资产 · 元素库 missing（0 个元素）',
    byName['元素库'].status === 'missing' && byName['元素库'].detail === '0 个元素', byName['元素库']);
  check('元素库缺口带 next_action',
    byName['元素库'].next_action.includes('元素库'), byName['元素库'].next_action);
  check('status_label 中文映射（supported/missing）',
    byName['需求'].status_label === '已支持' && byName['元素库'].status_label === '缺口',
    [byName['需求'].status_label, byName['元素库'].status_label]);

  check('执行能力 · 接口执行 supported / pytest + requests',
    byName['接口执行'].status === 'supported' && byName['接口执行'].detail === 'pytest + requests，可用');
  check('执行能力 · Web/TS supported（/health 200）',
    byName['Web/TS 执行'].status === 'supported'
    && byName['Web/TS 执行'].detail === 'TS 执行服务 http://127.0.0.1:8931 → HTTP 200',
    byName['Web/TS 执行']);
  check('执行能力 · macOS supported（darwin + osascript）',
    byName['macOS 桌面'].status === 'supported' && byName['macOS 桌面'].detail === 'osascript 可用',
    byName['macOS 桌面']);
  check('执行能力 · Appium supported（/status 200）',
    byName['移动/Windows（Appium）'].status === 'supported'
    && byName['移动/Windows（Appium）'].detail === 'Appium 可连接',
    byName['移动/Windows（Appium）']);

  check('适配能力 · 数据库 · sqlite supported + 适配器名',
    byName['数据库 · sqlite'].status === 'supported'
    && byName['数据库 · sqlite'].detail === '适配器 dbcheck.sqlite',
    byName['数据库 · sqlite']);
  check('适配能力 · 消息队列 · kafka missing + 明确缺口文案',
    byName['消息队列 · kafka'].status === 'missing'
    && byName['消息队列 · kafka'].detail === '没有适配器，平台会明确报不支持',
    byName['消息队列 · kafka']);
  check('执行层已覆盖的平台不重复报缺口（android/desktop 无行）',
    !ready.rows.some((r) => r.name === '运行平台 · android' || r.name === '运行平台 · desktop'),
    ready.rows.map((r) => r.name));

  check('质量闭环 · 用例 supported / 「3 条；执行 5 次」',
    byName['用例'].status === 'supported' && byName['用例'].detail === '3 条；执行 5 次', byName['用例']);
  check('质量闭环 · 发布门禁 partial（未配置）',
    byName['发布门禁'].status === 'partial' && byName['发布门禁'].detail === '未配置门禁',
    byName['发布门禁']);
  check('执行环境 · 本机检测 supported 且列出可用平台',
    byName['本机检测'].status === 'supported'
    && byName['本机检测'].detail.startsWith('可用：') && byName['本机检测'].detail.includes('macOS 桌面'),
    byName['本机检测']);

  check('summary 计数 = 行实际计数',
    ready.summary.supported === ready.rows.filter((r) => r.status === 'supported').length
    && ready.summary.partial === ready.rows.filter((r) => r.status === 'partial').length
    && ready.summary.missing === ready.rows.filter((r) => r.status === 'missing').length,
    ready.summary);
  check('summary.total = rows.length', ready.summary.total === ready.rows.length, ready.summary.total);
  check('summary.score 与计数自洽（11/14 → 78.6）',
    ready.summary.supported === 11 && ready.summary.partial === 1
    && ready.summary.missing === 2 && ready.summary.score === 78.6,
    ready.summary);
  check('next_actions 只收 missing/partial 且格式「名称：动作」',
    ready.next_actions.every((a) => a.includes('：')) && ready.next_actions.length === 3,
    ready.next_actions);
  check('next_actions 覆盖元素库 / Kafka / 门禁',
    ready.next_actions.some((a) => a.startsWith('元素库：'))
    && ready.next_actions.some((a) => a.startsWith('消息队列 · kafka：'))
    && ready.next_actions.some((a) => a.startsWith('发布门禁：')),
    ready.next_actions);

  // ---------- 3. 裸机（全不可达） ----------
  console.log('\n[3] 裸机探针（darwin / 全不可达）');
  const bareAudit = await buildCapabilityAudit(knowledgeOf(SECTIONS), {
    probes: bareProbes().probes,
    includeEnv: true,
  });
  const bareByName = ROWS_BY_NAME(bareAudit.rows);
  check('Web/TS 探不通 → partial',
    bareByName['Web/TS 执行'].status === 'partial'
    && bareByName['Web/TS 执行'].detail.startsWith('TS 执行服务不可达：'),
    bareByName['Web/TS 执行']);
  check('Web/TS partial → next_action 提示启动 runner',
    bareByName['Web/TS 执行'].next_action.includes('EXECUTOR_TS_URL'),
    bareByName['Web/TS 执行'].next_action);
  check('macOS 无 osascript → missing「缺少 osascript」',
    bareByName['macOS 桌面'].status === 'missing' && bareByName['macOS 桌面'].detail === '缺少 osascript',
    bareByName['macOS 桌面']);
  check('Appium 不可达 → missing「Appium 不可达（…）」',
    bareByName['移动/Windows（Appium）'].status === 'missing'
    && bareByName['移动/Windows（Appium）'].detail.startsWith('Appium 不可达（http://127.0.0.1:4723）'),
    bareByName['移动/Windows（Appium）']);
  check('执行环境全不可用 → missing「本机没有可用执行平台」',
    bareByName['本机检测'].status === 'missing'
    && bareByName['本机检测'].detail === '本机没有可用执行平台',
    bareByName['本机检测']);
  check('裸机下 next_actions 覆盖 Web/TS + macOS + Appium + 环境',
    ['Web/TS 执行：', 'macOS 桌面：', '移动/Windows（Appium）：', '本机检测：']
      .every((prefix) => bareAudit.next_actions.some((a) => a.startsWith(prefix))),
    bareAudit.next_actions);
  check('next_actions 最多 12 条', bareAudit.next_actions.length <= 12, bareAudit.next_actions.length);

  // ---------- 4. 探针分支文案 ----------
  console.log('\n[4] 探针分支');
  const ts503 = await buildCapabilityAudit(knowledgeOf(SECTIONS), {
    probes: makeProbes({ http: async () => ({ status: 503, body: '' }) }).probes,
  });
  const ts503Row = ROWS_BY_NAME(ts503.rows)['Web/TS 执行'];
  check('executor 503 → partial 且 detail 带 HTTP 503',
    ts503Row.status === 'partial' && ts503Row.detail === 'TS 执行服务 http://127.0.0.1:8931 → HTTP 503',
    ts503Row);
  check('executor 404 (<500) → supported（Django 判 <500）', await (async () => {
    const audit = await buildCapabilityAudit(knowledgeOf(SECTIONS), {
      probes: makeProbes({ http: async () => ({ status: 404, body: '' }) }).probes,
    });
    return ROWS_BY_NAME(audit.rows)['Web/TS 执行'].status === 'supported';
  })());

  const linux = await buildCapabilityAudit(knowledgeOf(SECTIONS), {
    probes: makeProbes({ platform: 'linux', which: () => '/usr/bin/osascript' }).probes,
  });
  check('非 darwin → macOS missing「当前主机不是 macOS」',
    ROWS_BY_NAME(linux.rows)['macOS 桌面'].detail === '当前主机不是 macOS',
    ROWS_BY_NAME(linux.rows)['macOS 桌面']);
  const winAudit = await buildCapabilityAudit(knowledgeOf(SECTIONS), {
    probes: makeProbes({ platform: 'win32' }).probes,
  });
  check('win32 主机同样判 macOS 不适用',
    ROWS_BY_NAME(winAudit.rows)['macOS 桌面'].detail === '当前主机不是 macOS');

  const appiumNotReady = await buildCapabilityAudit(knowledgeOf(SECTIONS), {
    probes: makeProbes({
      http: async (url) => (url.endsWith('/status')
        ? { status: 200, body: '{"value":{"ready":false}}' }
        : { status: 200, body: '{}' }),
    }).probes,
  });
  check('Appium ready=false → missing「Appium 已启动但未就绪」',
    ROWS_BY_NAME(appiumNotReady.rows)['移动/Windows（Appium）'].detail === 'Appium 已启动但未就绪',
    ROWS_BY_NAME(appiumNotReady.rows)['移动/Windows（Appium）']);

  const appium503 = await buildCapabilityAudit(knowledgeOf(SECTIONS), {
    probes: makeProbes({
      http: async (url) => (url.endsWith('/status') ? { status: 503, body: '' } : { status: 200, body: '{}' }),
    }).probes,
  });
  check('Appium /status 503 → missing「Appium /status HTTP 503」',
    ROWS_BY_NAME(appium503.rows)['移动/Windows（Appium）'].detail === 'Appium /status HTTP 503',
    ROWS_BY_NAME(appium503.rows)['移动/Windows（Appium）']);

  const appiumUrl = makeProbes({ env: { APPIUM_URL: 'http://10.0.0.9:4723/' }, http: async () => ({ status: 200, body: '{}' }) });
  await buildCapabilityAudit(knowledgeOf(SECTIONS), { probes: appiumUrl.probes });
  check('APPIUM_URL 生效且末尾斜杠不产生双斜杠',
    appiumUrl.calls.http.some((c) => c.url === 'http://10.0.0.9:4723/status'),
    appiumUrl.calls.http.map((c) => c.url));

  const execUrl = makeProbes({ env: { EXECUTOR_TS_URL: 'http://10.0.0.8:8931/' }, http: async () => ({ status: 200, body: '' }) });
  await buildCapabilityAudit(knowledgeOf(SECTIONS), { probes: execUrl.probes });
  check('EXECUTOR_TS_URL 生效且末尾斜杠被裁掉',
    execUrl.calls.http.some((c) => c.url === 'http://10.0.0.8:8931/health'),
    execUrl.calls.http.map((c) => c.url));

  // ---------- 5. 无能力矩阵时按 stack_profile 重算 ----------
  console.log('\n[5] capability_matrix 缺失 → evaluateCapabilities 兜底');
  const fallbackSections = {
    ...SECTIONS,
    capability_matrix: undefined,
    stack_profile: {
      capabilities: { database: [{ tech: 'mysql' }], queue: [{ tech: 'pulsar' }] },
      platforms: ['web', 'desktop'],
    },
  };
  const fallback = await buildCapabilityAudit(knowledgeOf(fallbackSections), { probes: readyProbes().probes });
  const fbNames = fallback.rows.map((r) => r.name);
  check('兜底矩阵：数据库 · mysql supported（适配器 dbcheck.mysql）',
    fallback.rows.some((r) => r.name === '数据库 · mysql' && r.status === 'supported'
      && r.detail === '适配器 dbcheck.mysql'),
    fallback.rows.filter((r) => r.area === '适配能力'));
  check('兜底矩阵：运行平台 · web supported（playwright）',
    fallback.rows.some((r) => r.name === '运行平台 · web' && r.detail === '适配器 playwright'));
  check('兜底矩阵：队列 pulsar 缺口',
    fallback.rows.some((r) => r.name === '消息队列 · pulsar' && r.status === 'missing'));
  check('兜底矩阵：platform desktop 缺口被跳过', !fbNames.includes('运行平台 · desktop'), fbNames);

  const evalOut = evaluateCapabilities({
    capabilities: { database: [{ tech: 'sqlite' }] },
    platforms: ['api'],
  });
  check('evaluateCapabilities 键集合 = supported/gaps/summary',
    keysOf(evalOut) === 'gaps,summary,supported', keysOf(evalOut));
  check('evaluateCapabilities 行键与 Django 一致',
    keysOf(evalOut.supported[0]) === 'adapter,capability,capability_label,evidence,scope,tech',
    keysOf(evalOut.supported[0]));
  check('evaluateCapabilities 默认 scope = prod',
    evalOut.supported[0].scope === 'prod', evalOut.supported[0].scope);

  // ---------- 6. 空 sections / 空 history ----------
  console.log('\n[6] 空 sections / 空 history');
  const emptySectionsAudit = await buildCapabilityAudit(knowledgeOf({}), { probes: bareProbes().probes });
  check('空 sections 仍有 4 个区（无适配行时不写空区）',
    eq([...new Set(emptySectionsAudit.rows.map((r) => r.area))],
      ['知识资产', '执行能力', '质量闭环', '执行环境']),
    [...new Set(emptySectionsAudit.rows.map((r) => r.area))]);
  check('空 sections：知识资产 5 行全 missing',
    emptySectionsAudit.rows.filter((r) => r.area === '知识资产').every((r) => r.status === 'missing'));
  const emptyQuality = ROWS_BY_NAME(emptySectionsAudit.rows);
  check('无 history → 用例 partial「0 条；执行 0 次」',
    emptyQuality['用例'].status === 'partial' && emptyQuality['用例'].detail === '0 条；执行 0 次',
    emptyQuality['用例']);
  check('无 gate → 发布门禁 partial「未配置门禁」',
    emptyQuality['发布门禁'].status === 'partial' && emptyQuality['发布门禁'].detail === '未配置门禁');

  const gateAudit = await buildCapabilityAudit(
    knowledgeOf({ ...SECTIONS, gate: { min_coverage: 0.9 } }),
    { probes: readyProbes().probes },
  );
  check('配置了 gate → 发布门禁 supported「已配置门禁」',
    ROWS_BY_NAME(gateAudit.rows)['发布门禁'].status === 'supported'
    && ROWS_BY_NAME(gateAudit.rows)['发布门禁'].detail === '已配置门禁',
    ROWS_BY_NAME(gateAudit.rows)['发布门禁']);

  // ---------- 7. 未知项目 ----------
  console.log('\n[7] 未知项目');
  let notFoundStatus = 0;
  try {
    await emptyService.capabilityAudit(999);
  } catch (err) {
    notFoundStatus = err && err.getStatus ? err.getStatus() : -1;
  }
  check('未知项目抛 404', notFoundStatus === 404, notFoundStatus);

  // ---------- 8. 路由接线 ----------
  console.log('\n[8] 路由接线（编译产物）');
  const insightsCtrl = fs.readFileSync(
    path.join(__dirname, '..', 'dist', 'insights', 'insights.controller.js'), 'utf8');
  const parityCtrl = fs.readFileSync(
    path.join(__dirname, '..', 'dist', 'parity', 'parity.controller.js'), 'utf8');
  check('insights 控制器含 capability-audit 路由', insightsCtrl.includes('capability-audit'));
  check('insights 控制器仍含 environment-check 路由', insightsCtrl.includes('environment-check'));
  check('parity 控制器已无 capability-audit 代理', !parityCtrl.includes('capability-audit'));

  console.log(`\n[check-capability-audit] ${total} 项断言，${failures === 0 ? '全部通过' : `${failures} 项失败`}`);
  process.exit(failures === 0 ? 0 : 1);
})().catch((err) => {
  console.error('[check-capability-audit] 运行异常：', err);
  process.exit(2);
});
