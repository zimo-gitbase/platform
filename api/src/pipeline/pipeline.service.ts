/**
 * 一键全流程编排 + AI 测试主管（移植 Django apps/pipeline/services.py）。
 * 八阶段固定顺序串行执行，每阶段失败不中断后续阶段；终局按规则裁决
 * pass / conditional / fail，收尾自动生成一份主管简报（LLM 优先、规则回退）。
 * 各阶段只调用既有域服务，不重写任何引擎逻辑。
 * 异步口径与 Django 线程版一致：startPipeline 建记录后 fire-and-forget 启动，
 * 立即返回，进度靠前端轮询详情。
 */
import { Injectable } from '@nestjs/common';
import { PrismaService } from '../prisma/prisma.service';
import { LlmService } from '../common/llm';
import { ProjectsExtService } from '../projects-ext/projects-ext.service';
import { FuzzService, serializeFuzzRun } from '../projects-ext/fuzz';
import { CasegenService } from '../requirements/casegen';
import { CodegenService } from '../codegen/codegen.service';
import { PlansService } from '../executions/plans.service';
import { SecscanService } from '../secscan/secscan.service';
import { PerfService, pyRound, pyFloatStr } from '../perf/perf.service';
import { ChaosService } from '../chaos/chaos.service';
import { AssistantService } from '../assistant/assistant.service';
import { pyJsonDumps } from '../codegen/text-utils';

export const STAGE_DEFS: Array<[string, string]> = [
  ['env_check', '环境自检'],
  ['prepare_cases', '需求与用例准备'],
  ['generate_code', '代码生成'],
  ['execute_plan', '执行测试计划'],
  ['fuzz', '接口 Fuzz'],
  ['security', '安全扫描'],
  ['perf', '性能检查'],
  ['chaos', '故障演练'],
];
export const STAGE_NAMES: Record<string, string> = Object.fromEntries(STAGE_DEFS);

export const VERDICT_LABEL: Record<string, string> = {
  pass: '通过', conditional: '有条件通过', fail: '不通过',
};

/** Python 真值判断（空 dict/list、''、0、None、False 均为假）。 */
export function pyTruthy(v: any): boolean {
  if (v === null || v === undefined || v === false || v === 0 || v === '') return false;
  if (Array.isArray(v) && v.length === 0) return false;
  if (typeof v === 'object' && Object.keys(v).length === 0) return false;
  return true;
}

/** Python `a or b`：a 为假值时取 b。 */
function pyOr<T>(v: any, fallback: T): T {
  return pyTruthy(v) ? v : fallback;
}

/** Python str(标量)：None→'None'、bool→'True'/'False'、float 走 pyFloatStr。 */
export function pyStr(v: any): string {
  if (v === null || v === undefined) return 'None';
  if (typeof v === 'boolean') return v ? 'True' : 'False';
  if (typeof v === 'number') return pyFloatStr(v);
  return String(v);
}

function errMsg(exc: unknown): string {
  return exc instanceof Error ? exc.message : String(exc);
}

function isoOrNull(d: any): string | null {
  return d ? new Date(d).toISOString() : null;
}

/** Django f"{timezone.now():%Y-%m-%d %H:%M}"（now 为 UTC，与 Python 侧一致）。 */
function stamp(d = new Date()): string {
  const p = (n: number) => String(n).padStart(2, '0');
  return `${d.getUTCFullYear()}-${p(d.getUTCMonth() + 1)}-${p(d.getUTCDate())} `
    + `${p(d.getUTCHours())}:${p(d.getUTCMinutes())}`;
}

export function serializeRun(run: any): Record<string, any> {
  return {
    id: run.id, project: run.projectId, name: run.name,
    status: run.status, verdict: run.verdict,
    config: run.config, stages: run.stages, summary: run.summary,
    ai_brief: run.aiBrief, ai_model: run.aiModel,
    created_by: run.createdById ? (run.createdBy?.username ?? null) : null,
    created_at: isoOrNull(run.createdAt),
    updated_at: isoOrNull(run.updatedAt),
    started_at: isoOrNull(run.startedAt),
    finished_at: isoOrNull(run.finishedAt),
  };
}

export function serializeBrief(brief: any): Record<string, any> {
  return {
    id: brief.id, project: brief.projectId,
    pipeline_run: brief.pipelineRunId,
    content: brief.content, model: brief.model, source: brief.source,
    created_by: brief.createdById ? (brief.createdBy?.username ?? null) : null,
    created_at: isoOrNull(brief.createdAt),
  };
}

// ---------------- 阶段启用与骨架 ----------------

export function stageEnabled(key: string, config: Record<string, any>): boolean {
  switch (key) {
    case 'env_check': return Boolean(config.env_check ?? true);
    case 'prepare_cases': return Boolean(config.prepare_cases ?? true);
    case 'generate_code': return Boolean(config.auto_code ?? false);
    case 'execute_plan': return Boolean(config.execute_plan ?? true);
    case 'fuzz': return Boolean(config.fuzz ?? false) && Boolean(config.base_url);
    case 'security': return pyTruthy(config.security_engines);
    case 'perf': return pyTruthy(config.perf_target);
    case 'chaos': return pyTruthy(config.chaos_target);
    default: return false;
  }
}

export function stagesSkeleton(): Array<Record<string, any>> {
  return STAGE_DEFS.map(([key, name]) => ({
    key, name, status: 'pending', summary: {},
    note: '', started_at: null, finished_at: null,
  }));
}

// ---------------- 裁决 ----------------

export function computeVerdict(summary: Record<string, any>): [string, string[]] {
  /** 规则裁决：返回 [verdict, reasons]。阻断项任一命中即 fail；
   * 无阻断但有次级风险为 conditional；否则 pass。
   * 注意：env_check 的异常项（abnormal）不入裁决（与 Django 一致，
   * compute_verdict 根本不读 env_check 汇总）。 */
  const failReasons: string[] = [];
  const condReasons: string[] = [];
  const ex = summary.execute_plan ?? {};
  if (typeof ex.failed === 'number' && Number.isInteger(ex.failed) && ex.failed > 0) {
    failReasons.push(`用例执行失败 ${ex.failed} 条`);
  }
  const sec = summary.security ?? {};
  if ((sec.new_high ?? 0) > 0) {
    failReasons.push(`安全扫描新增高危 ${sec.new_high} 条`);
  }
  const perf = summary.perf ?? {};
  if (perf.status === 'failed') {
    failReasons.push('性能检查未达标（status=failed）');
  }
  const failedStages: string[] = summary.failed_stages ?? [];
  if (failedStages.length) {
    const names = failedStages.map((k) => STAGE_NAMES[k] ?? k).join('、');
    failReasons.push(`阶段执行失败：${names}`);
  }
  if (failReasons.length) return ['fail', failReasons];
  if ((ex.flaky ?? 0) > 0) {
    condReasons.push(`存在 Flaky 用例 ${ex.flaky} 条（时好时坏，需治理）`);
  }
  if ((sec.new_medium ?? 0) > 0) {
    condReasons.push(`安全扫描新增中危 ${sec.new_medium} 条`);
  }
  if (pyTruthy(perf.breaches)) {
    condReasons.push('性能阈值突破：' + perf.breaches.slice(0, 3).map((b: any) => String(b)).join('；'));
  }
  const prep = summary.prepare_cases ?? {};
  if ((prep.uncovered_requirements ?? 0) > 0) {
    condReasons.push(`${prep.uncovered_requirements} 条需求尚无用例覆盖`);
  }
  const fz = summary.fuzz ?? {};
  if ((fz.failures ?? 0) > 0) {
    condReasons.push(`接口 Fuzz 失败项 ${fz.failures} 个`);
  }
  const ch = summary.chaos ?? {};
  if (ch.status === 'failed') {
    condReasons.push('故障演练未达预期（系统在故障注入下未按预期工作）');
  }
  if (condReasons.length) return ['conditional', condReasons];
  return ['pass', ['全部启用阶段完成，无执行失败、无新增高危、无次级风险']];
}

// ---------------- AI 测试主管简报 ----------------

export const SUPERVISOR_SYSTEM_PROMPT = `你是一名资深测试主管，正在向老板（项目负责人）汇报本轮测试结论。
必须只依据用户给出的证据（平台真实数据与本轮全流程汇总）作答，不许编造证据里没有的数字、编号或结论；证据不足处明确说「证据不足」。
引用具体对象时带上其编号（如 BUG-001、REQ-001、TC-001）。
输出固定四段、每段以标题开头、全中文、简洁有力：
【结论】能否发布，一句话给明确判断（可以发布 / 有条件发布 / 不建议发布）并点明最关键的原因。
【关键数据】用短句列出执行通过率、安全、性能等关键数字。
【主要风险】最多 5 条，按严重程度排序，每条带编号引用。
【建议下一步】最多 4 条，可执行、按优先级排序。`;

export function runEvidenceText(run: any): string {
  const lines = [`【本轮全流程】${run.name}（状态 ${run.status}，裁决 ${run.verdict || '未定'}）`];
  const summary = run.summary ?? {};
  if (pyTruthy(summary.verdict_reasons)) {
    lines.push('裁决依据：' + summary.verdict_reasons.map((r: any) => String(r)).join('；'));
  }
  for (const stage of run.stages ?? []) {
    const s = stage.summary ?? {};
    const compact = pyTruthy(s) ? pyJsonDumps(s).slice(0, 400) : '';
    lines.push(`- 阶段 ${stage.name}：${stage.status} ${compact} ${stage.note ?? ''}`.trimEnd());
  }
  return lines.join('\n');
}

@Injectable()
export class PipelineService {
  constructor(
    private readonly prisma: PrismaService,
    private readonly llm: LlmService,
    private readonly projectsExt: ProjectsExtService,
    private readonly fuzz: FuzzService,
    private readonly casegen: CasegenService,
    private readonly codegen: CodegenService,
    private readonly plans: PlansService,
    private readonly secscan: SecscanService,
    private readonly perf: PerfService,
    private readonly chaos: ChaosService,
    private readonly assistant: AssistantService,
  ) {}

  // ---------------- 各阶段实现（只调用既有域服务） ----------------

  private async stageEnvCheck(project: any, config: Record<string, any>): Promise<any> {
    // 复用 projects-ext 的 environmentCheck（其 checks 与 Django
    // collect_environment_checks 逐项对齐），取检查项列表后按 Django 口径汇总。
    const res: any = await this.projectsExt.environmentCheck(
      project.id, { base_url: config.base_url ?? '' });
    const checks: Array<Record<string, any>> = res.checks ?? [];
    const abnormal = checks.filter((c) => !c.ok).map((c) => c.name);
    return {
      total: checks.length, passed: checks.length - abnormal.length,
      abnormal: abnormal.length, abnormal_names: abnormal,
    };
  }

  private async stagePrepareCases(project: any, config: Record<string, any>, user: any): Promise<any> {
    const reqs = await this.prisma.requirement.findMany({
      where: { projectId: project.id }, orderBy: { id: 'asc' },
    });
    let generated = 0;
    let errors = 0;
    if (config.auto_cases) {
      for (const req of reqs) {
        const links = await this.prisma.requirementCaseLink.count({
          where: { requirementId: req.id },
        });
        if (links > 0) continue;
        try {
          const created = await this.casegen.generateCasesForRequirement(req, user);
          generated += created.length;
        } catch {
          errors += 1;
        }
      }
    }
    const linked = await this.prisma.requirementCaseLink.findMany({
      where: { requirement: { projectId: project.id } },
      select: { requirementId: true },
    });
    const linkedIds = new Set(linked.map((l) => l.requirementId));
    const uncovered = reqs.filter((r) => !linkedIds.has(r.id)).length;
    return {
      requirements: reqs.length,
      cases: await this.prisma.testCase.count({ where: { projectId: project.id } }),
      generated, errors,
      uncovered_requirements: uncovered,
    };
  }

  private async stageGenerateCode(project: any, _config: Record<string, any>, user: any): Promise<any> {
    const cases = await this.prisma.testCase.findMany({
      where: { projectId: project.id }, orderBy: { id: 'asc' },
    });
    let generated = 0;
    let skipped = 0;
    let candidates = 0;
    for (const tc of cases) {
      const artifact = await this.prisma.testCodeArtifact.findFirst({
        where: { testcaseId: tc.id }, select: { id: true },
      });
      if (artifact) continue;
      candidates += 1;
      try {
        await this.codegen.generate(tc.id, {}, user);
        generated += 1;
      } catch {
        skipped += 1;
      }
    }
    return { candidates, generated, skipped };
  }

  private async stageExecutePlan(project: any, config: Record<string, any>, user: any): Promise<any> {
    let plan: any;
    if (config.plan_id) {
      plan = await this.prisma.testPlan.findFirst({
        where: { id: Number(config.plan_id), projectId: project.id },
      });
      if (!plan) throw new Error('TestPlan matching query does not exist.');
    } else {
      const ids = (await this.prisma.testCase.findMany({
        where: { projectId: project.id }, orderBy: { id: 'asc' }, select: { id: true },
      })).map((c) => c.id);
      plan = await this.plans.createPlan(project, `全流程执行 ${stamp()}`, ids);
    }
    const result: any = await this.plans.runPlan(plan, {
      baseUrl: config.base_url ?? '', user, matrix: config.matrix ?? null,
    });
    const total = Math.trunc(Number(result.total ?? 0));
    const passed = Math.trunc(Number(result.passed ?? 0));
    const details: Array<Record<string, any>> = result.details ?? [];
    const defectCodes = details
      .filter((d) => d.defect && d.defect.created)
      .map((d) => d.defect.code);
    return {
      plan_id: plan.id, run_id: result.run_id ?? null,
      total, passed,
      failed: Math.trunc(Number(result.failed ?? 0)),
      skipped: Math.trunc(Number(result.skipped ?? 0)),
      pass_rate: total ? pyRound(passed / total, 4) : 0,
      flaky: details.filter((d) => d.flaky).length,
      defect_codes: defectCodes,
    };
  }

  private async stageFuzz(project: any, config: Record<string, any>, user: any): Promise<any> {
    const run = await this.fuzz.runFuzz(project, {
      baseUrl: config.base_url, maxExamples: config.fuzz_examples ?? 30, user,
    });
    const data = serializeFuzzRun(run);
    const summary: Record<string, any> = pyOr(data.summary, {});
    return {
      status: run.status,
      tests: summary.tests ?? 0,
      failures: summary.failures ?? 0,
      defect_codes: data.defect_codes ?? [],
    };
  }

  private async stageSecurity(project: any, config: Record<string, any>, user: any): Promise<any> {
    const engines: string[] = config.security_engines ?? [];
    const result: Record<string, any> = { engines: {}, new_high: 0, new_medium: 0, defect_codes: [] };
    for (const engine of engines) {
      const target = (engine === 'zap' || engine === 'nuclei')
        ? pyOr(config.web_url, config.base_url ?? '')
        : (config.code_dir ?? '');
      let entry: Record<string, any>;
      try {
        const srun = await this.secscan.runSecurityScan(project, { engine, target, user });
        const newKeys = new Set<string>(srun.newFindingKeys ?? []);
        const findings: Array<Record<string, any>> = srun.findings ?? [];
        entry = {
          status: srun.status, new: newKeys.size,
          new_high: findings.filter((f) => newKeys.has(f.fingerprint) && f.severity === 'high').length,
          new_medium: findings.filter((f) => newKeys.has(f.fingerprint) && f.severity === 'medium').length,
          defect_codes: [...(srun.defectCodes ?? [])],
        };
      } catch (exc) { // 单个引擎异常不拖垮整个安全阶段
        entry = {
          status: 'error', new: 0, new_high: 0, new_medium: 0,
          defect_codes: [], error: errMsg(exc).slice(0, 300),
        };
      }
      result.engines[engine] = entry;
      result.new_high += entry.new_high;
      result.new_medium += entry.new_medium;
      result.defect_codes.push(...entry.defect_codes);
    }
    return result;
  }

  private async stagePerf(project: any, config: Record<string, any>, user: any): Promise<any> {
    const run = await this.perf.runPerfCheck(project, {
      kind: 'k6', targetUrl: config.perf_target,
      config: config.perf_config ?? {}, user,
    });
    const data = this.perf.serialize(run);
    return {
      status: run.status,
      p95_ms: data.metrics?.p95_ms ?? null,
      breaches: data.breaches ?? [],
      defect_code: data.defect?.code ?? null,
    };
  }

  private async stageChaos(project: any, config: Record<string, any>, user: any): Promise<any> {
    const run = await this.chaos.runChaos(project, {
      name: '全流程故障演练', targetUrl: config.chaos_target,
      toxicType: config.chaos_toxic ?? 'latency',
      params: pyOr(config.chaos_params, {}),
      expectation: pyOr(config.chaos_expectation, { mode: 'completes' }),
      user,
    });
    const data = this.chaos.serialize(run);
    return { status: run.status, note: data.note ?? '' };
  }

  private stageFuncs(): Record<string, (p: any, c: Record<string, any>, u: any) => Promise<any>> {
    return {
      env_check: (p, c) => this.stageEnvCheck(p, c),
      prepare_cases: (p, c, u) => this.stagePrepareCases(p, c, u),
      generate_code: (p, c, u) => this.stageGenerateCode(p, c, u),
      execute_plan: (p, c, u) => this.stageExecutePlan(p, c, u),
      fuzz: (p, c, u) => this.stageFuzz(p, c, u),
      security: (p, c, u) => this.stageSecurity(p, c, u),
      perf: (p, c, u) => this.stagePerf(p, c, u),
      chaos: (p, c, u) => this.stageChaos(p, c, u),
    };
  }

  // ---------------- 编排主流程 ----------------

  /** 建运行记录并以不阻塞方式异步执行，立即返回（页面轮询详情看进度）。 */
  async startPipeline(project: any, config: Record<string, any> | null,
                      user: any = null, name = ''): Promise<any> {
    const cfg = config ?? {};
    const run = await this.prisma.pipelineRun.create({
      data: {
        projectId: project.id,
        name: name || `一键全流程 ${stamp()}`,
        config: cfg as any,
        stages: stagesSkeleton() as any,
        summary: {},
        status: 'running',
        createdById: user?.id ?? null,
      },
      include: { createdBy: { select: { username: true } } },
    });
    // fire-and-forget：runPipeline 内部已全兜底，此处再吞一层防未处理拒绝
    void this.runPipeline(run.id).catch(() => undefined);
    return run;
  }

  /** 同步执行一轮全流程（异步入口的实际执行体）。 */
  async runPipeline(runId: number): Promise<any> {
    let run = await this.prisma.pipelineRun.findUnique({ where: { id: runId } });
    if (!run) return null;
    try {
      const project = await this.prisma.project.findUnique({ where: { id: run.projectId } });
      const config = (run.config ?? {}) as Record<string, any>;
      const user = run.createdById
        ? await this.prisma.user.findUnique({ where: { id: run.createdById } })
        : null;
      const stages: Array<Record<string, any>> =
        Array.isArray(run.stages) && (run.stages as any[]).length === STAGE_DEFS.length
          ? (run.stages as Array<Record<string, any>>)
          : stagesSkeleton();
      const summary: Record<string, any> = { ...(((run.summary ?? {}) as Record<string, any>)) };
      run = await this.prisma.pipelineRun.update({
        where: { id: runId },
        data: { status: 'running', startedAt: new Date(), stages: stages as any },
      });
      const funcs = this.stageFuncs();
      for (const stage of stages) {
        const key = stage.key as string;
        if (!stageEnabled(key, config)) {
          stage.status = 'skipped';
          await this.prisma.pipelineRun.update({
            where: { id: runId }, data: { stages: stages as any },
          });
          continue;
        }
        stage.status = 'running';
        stage.started_at = new Date().toISOString();
        await this.prisma.pipelineRun.update({
          where: { id: runId }, data: { stages: stages as any },
        });
        try {
          const stageSummary = await funcs[key](project, config, user);
          stage.summary = stageSummary;
          stage.status = 'done';
          summary[key] = stageSummary;
        } catch (exc) { // 单阶段失败不中断后续阶段
          stage.status = 'failed';
          stage.note = errMsg(exc).slice(0, 500);
          summary[key] = { error: errMsg(exc).slice(0, 500) };
        }
        stage.finished_at = new Date().toISOString();
        await this.prisma.pipelineRun.update({
          where: { id: runId }, data: { stages: stages as any, summary: summary as any },
        });
      }
      summary.failed_stages = stages.filter((s) => s.status === 'failed').map((s) => s.key);
      const [verdict, reasons] = computeVerdict(summary);
      summary.verdict_reasons = reasons;
      run = await this.prisma.pipelineRun.update({
        where: { id: runId },
        data: {
          summary: summary as any, stages: stages as any, verdict,
          status: 'done', finishedAt: new Date(),
        },
      });
    } catch {
      try {
        await this.prisma.pipelineRun.update({
          where: { id: runId }, data: { status: 'failed', finishedAt: new Date() },
        });
      } catch { /* 与 Django 同：兜底写入失败也吞掉 */ }
    }
    // 收尾主管简报：失败不影响运行终态
    try {
      const fresh = await this.prisma.pipelineRun.findUnique({
        where: { id: runId }, include: { createdBy: true },
      });
      if (fresh) {
        const project = await this.prisma.project.findUnique({ where: { id: fresh.projectId } });
        await this.generateBrief(project, fresh, fresh.createdBy ?? null);
      }
    } catch (exc) {
      try {
        const cur = await this.prisma.pipelineRun.findUnique({ where: { id: runId } });
        await this.prisma.pipelineRun.update({
          where: { id: runId },
          data: {
            summary: {
              ...(((cur?.summary ?? {}) as Record<string, any>)),
              brief_error: errMsg(exc).slice(0, 300),
            } as any,
          },
        });
      } catch { /* 忽略 */ }
    }
    return run;
  }

  // ---------------- AI 测试主管简报 ----------------

  /** 规则版简报：大模型不可用时的兜底，与 LLM 版同结构。 */
  private async ruleBrief(project: any, run: any): Promise<string> {
    const lines: string[] = ['（规则版：大模型未配置或不可用）'];
    const openDefects = await this.prisma.defect.count({
      where: { projectId: project.id, status: { notIn: ['closed', 'verified'] } },
    });
    if (run) {
      const summary = run.summary ?? {};
      const verdict = run.verdict || 'pass';
      const reasons: any[] = summary.verdict_reasons ?? [];
      const ex = summary.execute_plan ?? {};
      const sec = summary.security ?? {};
      const perf = summary.perf ?? {};
      const conclusion = ({
        pass: '可以发布：本轮全流程未发现阻断问题。',
        conditional: '有条件发布：无阻断问题，但存在次级风险需跟踪处理。',
        fail: '不建议发布：存在阻断问题，先修复并回归再评估。',
      } as Record<string, string>)[verdict];
      lines.push(`【结论】${conclusion}`);
      lines.push('【关键数据】');
      if (pyTruthy(ex)) {
        lines.push(`- 用例执行：共 ${ex.total ?? 0} 条，通过 ${ex.passed ?? 0}，`
          + `失败 ${ex.failed ?? 0}，通过率 ${pyStr(ex.pass_rate ?? 0)}`);
      }
      if (pyTruthy(sec)) {
        lines.push(`- 安全扫描：新增高危 ${sec.new_high ?? 0} 条，新增中危 ${sec.new_medium ?? 0} 条`);
      }
      if (pyTruthy(perf)) {
        const p95 = perf.p95_ms === undefined ? '-' : pyStr(perf.p95_ms);
        lines.push(`- 性能检查：状态 ${perf.status ?? '-'}，p95 ${p95}ms`);
      }
      lines.push(`- 当前未关闭缺陷：${openDefects} 个`);
      lines.push('【主要风险】');
      const risks = reasons.length ? reasons.map((r) => String(r)) : ['未发现显著风险'];
      risks.slice(0, 5).forEach((r, i) => lines.push(`${i + 1}. ${r}`));
      lines.push('【建议下一步】');
      const steps: string[] = [];
      if ((sec.new_high ?? 0) > 0) steps.push('优先修复安全新增高危并复扫确认');
      if (typeof ex.failed === 'number' && Number.isInteger(ex.failed) && ex.failed > 0) {
        steps.push('定位执行失败用例，修复后回归本轮计划');
      }
      const prep = summary.prepare_cases ?? {};
      if ((prep.uncovered_requirements ?? 0) > 0) {
        steps.push(`为 ${prep.uncovered_requirements} 条未覆盖需求补充用例`);
      }
      if ((ex.flaky ?? 0) > 0) steps.push('治理 Flaky 用例，避免回归信号失真');
      steps.push('保持定时回归节奏，关注未关闭缺陷收敛');
      steps.slice(0, 4).forEach((s, i) => lines.push(`${i + 1}. ${s}`));
    } else {
      lines.push('【结论】本轮为手动简报（未绑定全流程运行），以下为项目当前总体情况。');
      lines.push('【关键数据】');
      const reqCount = await this.prisma.requirement.count({ where: { projectId: project.id } });
      const caseCount = await this.prisma.testCase.count({ where: { projectId: project.id } });
      lines.push(`- 需求 ${reqCount} 条，用例 ${caseCount} 条`);
      lines.push(`- 当前未关闭缺陷：${openDefects} 个`);
      const latest = await this.prisma.pipelineRun.findFirst({
        where: { projectId: project.id },
        orderBy: [{ createdAt: 'desc' }, { id: 'desc' }],
      });
      if (latest) {
        lines.push(`- 最近一轮全流程：${latest.name}，裁决 ${latest.verdict || '未定'}`);
      }
      lines.push('【主要风险】');
      lines.push(openDefects
        ? `1. 未关闭缺陷 ${openDefects} 个，需持续收敛`
        : '1. 未发现显著风险');
      lines.push('【建议下一步】');
      lines.push('1. 发起一轮一键全流程，获取完整分阶段数据后再做发布判断');
    }
    return lines.join('\n');
  }

  /** 生成主管简报并落库；LLM 可用时走大模型（证据包+本轮汇总），否则规则版兜底。
   * run 不为空时同步回写 run.aiBrief / aiModel。 */
  async generateBrief(project: any, run: any = null, user: any = null): Promise<any> {
    const evidenceParts: string[] = [];
    try {
      const { text } = await this.assistant.buildContext(project);
      if (text) evidenceParts.push(text);
    } catch { /* 证据包组装失败不阻断简报 */ }
    if (run) evidenceParts.push(runEvidenceText(run));
    let content: string | null = null;
    let model = '';
    if (this.llm.configured()) {
      const evidence = evidenceParts.join('\n\n') || '（无可用证据）';
      const text = await this.llm.chatText(
        SUPERVISOR_SYSTEM_PROMPT,
        [{ role: 'user', content: `【证据】\n${evidence}\n\n请按四段结构输出主管简报。` }],
        120);
      if (text) {
        content = text;
        model = ((await this.llm.status()).model || 'llm').slice(0, 100);
      }
    }
    if (!content) {
      content = await this.ruleBrief(project, run);
      model = '';
    }
    const brief = await this.prisma.supervisorBrief.create({
      data: {
        projectId: project.id,
        pipelineRunId: run?.id ?? null,
        content, model,
        source: run ? 'pipeline' : 'manual',
        createdById: user?.id ?? null,
      },
      include: { createdBy: { select: { username: true } } },
    });
    if (run) {
      await this.prisma.pipelineRun.update({
        where: { id: run.id }, data: { aiBrief: content, aiModel: model },
      });
    }
    return brief;
  }
}
