/**
 * 能力自评（Django `apps/projects/audit.py::audit` 的原生移植）。
 *
 * 事实来源与 Django 完全同源，不臆造：
 *   1. 知识资产：ProjectKnowledge.sections 的 requirements / apis / data_model / code_map / elements；
 *   2. 执行能力：接口执行固定 supported；Web/TS 探测 `${EXECUTOR_TS_URL}/health`（status < 500）；
 *      macOS 探测 darwin + osascript；Appium 探测 `${APPIUM_URL}/status`（value.ready === false 即未就绪）；
 *   3. 适配能力：sections.capability_matrix，缺失时按 stack_profile 重算（等价 `capabilities.evaluate`）；
 *      执行层已覆盖的平台（desktop/android/ios/windows）不重复报缺口；
 *   4. 质量闭环：sections.history（用例/执行数）与 sections.gate（门禁是否配置）；
 *   5. 执行环境：复用 `environment-check.ts::checkAll` 的 platforms 摘要（Django `envcheck.check_all`）。
 *
 * 输出键与 Django 逐键一致：has_knowledge / rows / summary / next_actions / note，
 * 有知识时额外 built_at（Django 无知识分支不返回 built_at）。
 * 行键：area / name / status / status_label / detail / next_action / evidence。
 *
 * 探测全部走 `EnvProbes` 注入点：默认用 environment-check 的真实实现，
 * `api/scripts/check-capability-audit.js` 注入 fake 探针 + fake Prisma 做离线契约校验。
 */
import { EnvProbes, checkAll, defaultProbes } from './environment-check';
import { asArray, asObject, djangoIso, round1 } from './util';

/** Django `STATUS_LABEL`。 */
const STATUS_LABEL: Record<string, string> = {
  supported: '已支持',
  partial: '部分支持',
  missing: '缺口',
};

const DEFAULT_EXECUTOR_URL = 'http://127.0.0.1:8931';
const DEFAULT_APPIUM_URL = 'http://127.0.0.1:4723';

/**
 * Django `capabilities.ADAPTERS` 原样搬运：能力 → {技术栈: 适配器标识}。
 * 未列出的技术栈视为「无适配器」，在自评里就是明确缺口。
 */
const ADAPTERS: Record<string, Record<string, string>> = {
  database: {
    sqlite: 'dbcheck.sqlite', postgresql: 'dbcheck.postgres',
    mysql: 'dbcheck.mysql', prisma: 'dbcheck.dsn', sqlalchemy: 'dbcheck.dsn',
    sequelize: 'dbcheck.dsn', typeorm: 'dbcheck.dsn', gorm: 'dbcheck.dsn',
  },
  queue: {
    redis: 'taskcheck.redis_len', bullmq: 'taskcheck.redis_len',
    bull: 'taskcheck.redis_len', sql: 'taskcheck.sql_absent',
    kafka: 'protocol.kafka_topics', rabbitmq: 'protocol.rabbit_depth',
    sqs: 'protocol.sqs_depth', celery: 'protocol.celery_queue',
  },
  scheduler: {
    sql_heartbeat: 'taskcheck.sql_absent', node_cron: 'taskcheck.sql_absent',
    node_schedule: 'taskcheck.sql_absent', celery: 'protocol.celery_queue',
    apscheduler: 'taskcheck.sql_absent', quartz: 'taskcheck.sql_absent',
    kubernetes_cronjob: 'taskcheck.sql_absent', bullmq_repeat: 'protocol.celery_queue',
  },
  cache: { redis: 'taskcheck.redis_len' },
  platform: { web: 'playwright', api: 'http' },
};

const CAP_LABEL: Record<string, string> = {
  database: '数据库', queue: '消息队列', scheduler: '定时任务',
  cache: '缓存', platform: '运行平台',
};

export interface CapabilityRow {
  area: string;
  name: string;
  status: 'supported' | 'partial' | 'missing' | string;
  status_label: string;
  detail: string;
  next_action: string;
  evidence: Record<string, any>;
}

export interface CapabilitySummary {
  supported: number;
  partial: number;
  missing: number;
  total: number;
  /** 覆盖率只算支持项占比；Django 的「无知识库」分支不返回该键，故可选。 */
  score?: number;
}

export interface CapabilityAuditResult {
  has_knowledge: boolean;
  rows: CapabilityRow[];
  summary: CapabilitySummary;
  next_actions: string[];
  built_at?: string;
  note: string;
}

/** 知识快照：只用到 sections 与 createdAt（Django `snap.sections` / `snap.created_at`）。 */
export interface KnowledgeSnapshot {
  sections?: unknown;
  createdAt?: Date | string | null;
}

/** Django `_row()`：evidence 缺省给 {}，status_label 走固定映射。 */
function row(
  area: string,
  name: string,
  status: string,
  detail: string,
  nextAction = '',
  evidence?: Record<string, any>,
): CapabilityRow {
  return {
    area,
    name,
    status,
    status_label: STATUS_LABEL[status] ?? status,
    detail,
    next_action: nextAction,
    evidence: evidence ?? {},
  };
}

/** Django `int(x or 0)` 的等价：非数字 → 0。 */
function intOrZero(value: unknown): number {
  if (value === null || value === undefined || value === '') return 0;
  const n = Number(value);
  return Number.isFinite(n) ? Math.trunc(n) : 0;
}

/**
 * Django `apps/projects/capabilities.py::evaluate` 的等价实现。
 * supported/gaps 的行键、默认值、证据占位全部照搬。
 */
export function evaluateCapabilities(profile: Record<string, any>): {
  supported: Record<string, any>[];
  gaps: Record<string, any>[];
  summary: { supported: number; gaps: number; capabilities: string[] };
} {
  const supported: Record<string, any>[] = [];
  const gaps: Record<string, any>[] = [];
  const capabilities = asObject(profile.capabilities);
  for (const [cap, items] of Object.entries(capabilities)) {
    for (const item of asArray<Record<string, any>>(items)) {
      const tech = item?.tech ?? '';
      const adapter = (ADAPTERS[cap] ?? {})[tech] ?? '';
      const rowData = {
        capability: cap,
        capability_label: CAP_LABEL[cap] ?? cap,
        tech,
        scope: item?.scope ?? 'prod',
        adapter,
        evidence: item?.evidence ?? [],
      };
      (adapter ? supported : gaps).push(rowData);
    }
  }
  for (const platform of asArray<string>(profile.platforms)) {
    const adapter = (ADAPTERS.platform ?? {})[platform] ?? '';
    const rowData = {
      capability: 'platform',
      capability_label: CAP_LABEL.platform,
      tech: platform,
      scope: 'prod',
      adapter,
      evidence: [{ file: '', detail: 'platform hint' }],
    };
    (adapter ? supported : gaps).push(rowData);
  }
  return {
    supported,
    gaps,
    summary: {
      supported: supported.length,
      gaps: gaps.length,
      capabilities: [...new Set(gaps.map((g) => g.capability))].sort(),
    },
  };
}

function errText(err: unknown): string {
  if (err instanceof Error) return err.message;
  return String(err);
}

/** Django `EXECUTOR_TS_URL` 或默认地址，`rstrip("/")`。 */
function executorUrl(probes: EnvProbes): string {
  return (probes.env('EXECUTOR_TS_URL') || DEFAULT_EXECUTOR_URL).replace(/\/+$/, '');
}

/** Django `AppiumDriver().available({appium_url: os.environ.get("APPIUM_URL", "")})`。 */
async function appiumAvailable(probes: EnvProbes): Promise<[boolean, string]> {
  const base = (probes.env('APPIUM_URL') || DEFAULT_APPIUM_URL).replace(/\/+$/, '');
  try {
    const { status, body } = await probes.httpGet(`${base}/status`, 2000);
    let data: any = {};
    try {
      data = body ? JSON.parse(body) : {};
    } catch {
      data = {};
    }
    const value = (data && data.value) || {};
    if (value && typeof value === 'object' && value.ready === false) {
      return [false, 'Appium 已启动但未就绪'];
    }
    return status < 500
      ? [true, '']
      : [false, `Appium /status HTTP ${status}`];
  } catch (err) {
    return [false, `Appium 不可达（${base}）：${errText(err).slice(0, 120)}`];
  }
}

/** Django `MacOSDriver().available()`：darwin + osascript。 */
function macosAvailable(probes: EnvProbes): [boolean, string] {
  if (probes.platform !== 'darwin') return [false, '当前主机不是 macOS'];
  if (!probes.which('osascript')) return [false, '缺少 osascript'];
  return [true, ''];
}

export interface BuildAuditOptions {
  /** 是否附「执行环境 · 本机检测」行（Django `audit(include_env=True)` 默认 true）。 */
  includeEnv?: boolean;
  /** 探针注入（默认真实探测；校验脚本用 fake）。 */
  probes?: EnvProbes;
}

/**
 * 能力自评主体：`knowledge` 为 null 时返回 Django 的「无知识库」分支
 * （注意：该分支没有 built_at 键，与 Django 逐键一致）。
 */
export async function buildCapabilityAudit(
  knowledge: KnowledgeSnapshot | null | undefined,
  options: BuildAuditOptions = {},
): Promise<CapabilityAuditResult> {
  if (!knowledge) {
    return {
      has_knowledge: false,
      rows: [],
      summary: { supported: 0, partial: 0, missing: 0, total: 0 },
      next_actions: ['先构建项目知识库：知识页 → 立即构建'],
      note: '尚未构建知识库，无法自评',
    };
  }

  const sec = asObject(knowledge.sections);
  const profile = asObject(sec.stack_profile);
  const matrix = asObject(sec.capability_matrix);
  const matrixData = Object.keys(matrix).length ? matrix : evaluateCapabilities(profile);
  const rows: CapabilityRow[] = [];

  const count = (
    area: string,
    name: string,
    n: number,
    unit: string,
    minOk = 1,
    nextAction = '',
    evidence?: Record<string, any>,
  ): void => {
    const ok = n >= minOk;
    rows.push(row(area, name, ok ? 'supported' : 'missing', `${n} ${unit}`, ok ? '' : nextAction, evidence));
  };

  // ---- 知识资产 ----
  count('知识资产', '需求', asArray(sec.requirements).length, '条', 1,
    '导入需求文档，或先做接口发现');
  count('知识资产', '接口', asArray(sec.apis).length, '个', 1,
    '做接口发现（OpenAPI/源码扫描）');
  const sources = asObject(sec.sources);
  count('知识资产', '数据模型', asArray(sec.data_model).length, '张表', 1,
    '配置数据库 DSN 或提供 SQL/Prisma/Django models 后重建知识库',
    { source: sources.schema_from ?? null });
  const codeMap = asObject(sec.code_map);
  count('知识资产', '代码地图', intOrZero(codeMap.files), '个文件', 1,
    '在重建知识库时填代码目录');
  const elements = asObject(sec.elements);
  count('知识资产', '元素库', intOrZero(elements.element_count), '个元素', 1,
    '在元素库做 Web 元素采集（UI 用例需要）');

  // ---- 执行能力 ----
  const probes = options.probes ?? defaultProbes;
  rows.push(row('执行能力', '接口执行', 'supported', 'pytest + requests，可用'));

  const tsUrl = executorUrl(probes);
  let tsOk = false;
  let tsDetail = '未配置 EXECUTOR_TS_URL';
  try {
    if (tsUrl) {
      const { status } = await probes.httpGet(`${tsUrl}/health`, 2000);
      // Django 这里判 < 500（与 envcheck 的 < 400 不同），照搬。
      tsOk = status < 500;
      tsDetail = `TS 执行服务 ${tsUrl} → HTTP ${status}`;
    } else {
      tsDetail = 'TS 执行服务默认地址 127.0.0.1:8931 不可达';
    }
  } catch (err) {
    tsDetail = `TS 执行服务不可达：${errText(err).slice(0, 120)}`;
  }
  rows.push(row('执行能力', 'Web/TS 执行', tsOk ? 'supported' : 'partial', tsDetail,
    tsOk ? '' : '启动 runner 并配置 EXECUTOR_TS_URL'));

  const [macOk, macReason] = macosAvailable(probes);
  rows.push(row('执行能力', 'macOS 桌面', macOk ? 'supported' : 'missing',
    macReason || 'osascript 可用',
    macOk ? '' : '在 Mac 执行机授权辅助功能/屏幕录制'));

  const [appiumOk, appiumDetail] = await appiumAvailable(probes);
  rows.push(row('执行能力', '移动/Windows（Appium）', appiumOk ? 'supported' : 'missing',
    appiumDetail || 'Appium 可连接',
    appiumOk ? '' : '部署 Appium + 对应驱动（UiAutomator2/XCUITest/Windows）'));

  // ---- 适配能力（数据库/队列/缓存/定时任务/平台）----
  for (const item of asArray<Record<string, any>>(matrixData.supported)) {
    rows.push(row('适配能力', `${item.capability_label} · ${item.tech}`, 'supported',
      `适配器 ${item.adapter}`, '', { scope: item.scope ?? null }));
  }
  const execPlatforms = new Set(['desktop', 'android', 'ios', 'windows']);
  for (const item of asArray<Record<string, any>>(matrixData.gaps)) {
    if (item.capability === 'platform' && execPlatforms.has(item.tech)) {
      // 执行能力区已按真实驱动给出状态，避免重复报缺口
      continue;
    }
    rows.push(row('适配能力', `${item.capability_label} · ${item.tech}`, 'missing',
      '没有适配器，平台会明确报不支持',
      '接入对应协议适配器，或改用已支持技术栈',
      { scope: item.scope ?? null }));
  }

  // ---- 质量闭环（信息项，不参与分数）----
  const history = asObject(sec.history);
  const testcaseCount = intOrZero(history.testcases);
  rows.push(row('质量闭环', '用例', testcaseCount ? 'supported' : 'partial',
    `${testcaseCount} 条；执行 ${intOrZero(history.executions)} 次`,
    testcaseCount ? '' : '生成用例并执行，闭环才有数据'));
  const gate = asObject(sec.gate);
  const gateConfigured = Object.keys(gate).length > 0;
  rows.push(row('质量闭环', '发布门禁', gateConfigured ? 'supported' : 'partial',
    gateConfigured ? '已配置门禁' : '未配置门禁',
    gateConfigured ? '' : '在质量结论里配置门禁（覆盖率/失败率/阻断缺陷）'));

  // ---- 执行环境（复用 envcheck.checkAll 的可用平台标签）----
  if (options.includeEnv !== false) {
    try {
      const env = await checkAll({ probes });
      const avail = env.platforms.filter((p) => p.available).map((p) => p.label);
      rows.push(row('执行环境', '本机检测', avail.length ? 'supported' : 'missing',
        avail.length ? `可用：${avail.join('、')}` : '本机没有可用执行平台',
        avail.length ? '' : '打开「环境准备」按提示安装'));
    } catch (err) {
      rows.push(row('执行环境', '本机检测', 'partial',
        `检测失败：${errText(err).slice(0, 120)}`, '手动打开「环境准备」复检'));
    }
  }

  const summary: CapabilitySummary = {
    supported: rows.filter((r) => r.status === 'supported').length,
    partial: rows.filter((r) => r.status === 'partial').length,
    missing: rows.filter((r) => r.status === 'missing').length,
    total: rows.length,
    score: 0,
  };
  summary.score = summary.total ? round1((summary.supported / summary.total) * 100) : 0;
  const nextActions = rows
    .filter((r) => (r.status === 'missing' || r.status === 'partial') && r.next_action)
    .map((r) => `${r.name}：${r.next_action}`)
    .slice(0, 12);

  return {
    has_knowledge: true,
    rows,
    summary,
    next_actions: nextActions,
    built_at: djangoIso(knowledge.createdAt),
    note: '',
  };
}
