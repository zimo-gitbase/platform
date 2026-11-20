/**
 * insights 域服务：把 Django 三个只读审计接口原生化（效果基准 / 测试计划 / 过程审计）。
 *
 * 设计要点：
 * - 只依赖 `InsightsDb` 里那十几个查询方法 → 校验脚本可注入 fake（scripts/check-insights.js）；
 * - 聚合全部在内存完成（数据量=单项目级），少一次 SQL 也少一处方言差异；
 * - 输出键与 Django 一一对应，缺数据时给空数组 / 0 / 空串，绝不编造行。
 *
 * 能力自评（/capability-audit）已原生：ProjectKnowledge.sections 进 Nest 数据模型后，
 * 由 `capability-audit.ts::buildCapabilityAudit` + envcheck 探针等价重算，详见 docs/nestjs-parity.md。
 */
import { Injectable } from '@nestjs/common';
import { PrismaService } from '../prisma/prisma.service';
import { notFound } from '../testcases/testcases.service';
import { InsightsDb } from './db';
import { buildCapabilityAudit } from './capability-audit';
import { buildEffectiveness, CaseFacts } from './effectiveness';
import { EnvProbes } from './environment-check';
import { buildProcessAudit } from './process-audit';
import { buildTestPlan, TestLevelRunFacts } from './test-plan';
import { decideRelease } from './release';
import { asArray } from './util';

/** Django 口径：assert 处的单词边界，或 expect 后紧跟半角左括号。码点拼装避免正则括号配对问题。 */
const ASSERT_RE = /\bassert\b/;
const EXPECT_CALL = String.fromCharCode(101, 120, 112, 101, 99, 116, 40);

function codeHasAssertion(content: string): boolean {
  return ASSERT_RE.test(content) || content.indexOf(EXPECT_CALL) >= 0;
}

@Injectable()
export class InsightsService {
  constructor(private readonly prisma: PrismaService) {}

  /** service 只用 InsightsDb 声明的方法，便于用 fake 注入做校验。 */
  private get db(): InsightsDb {
    return this.prisma as unknown as InsightsDb;
  }

  async getProjectOr404(projectId: number) {
    const project = await this.db.project.findUnique({
      where: { id: projectId }, include: { owner: true },
    });
    if (!project) throw notFound();
    return project;
  }

  // ---------- GET /api/projects/:id/capability-audit ----------

  /**
   * 能力自评：先 404 校验项目（对齐 Django `get_object_or_404`），再取最新知识快照。
   * 没有快照 → has_knowledge=false（Django 同分支，无 built_at 键）。
   */
  async capabilityAudit(projectId: number, options: { probes?: EnvProbes } = {}) {
    await this.getProjectOr404(projectId);
    const knowledge = await this.db.projectKnowledge.findUnique({ where: { projectId } });
    return buildCapabilityAudit(knowledge, { probes: options.probes });
  }

  // ---------- GET /api/projects/:id/effectiveness ----------

  async effectiveness(projectId: number) {
    await this.getProjectOr404(projectId);
    const defects = await this.db.defect.findMany({
      where: { projectId }, orderBy: { id: 'asc' },
    });
    const defectIds = defects.map((d) => d.id);
    const links = defectIds.length
      ? await this.db.caseDefectLink.findMany({
        where: { defectId: { in: defectIds } }, orderBy: { id: 'asc' },
      })
      : [];

    const caseIdsByDefect = new Map<number, number[]>();
    const caseIds = new Set<number>();
    for (const link of links) {
      const list = caseIdsByDefect.get(link.defectId) ?? [];
      list.push(link.testcaseId);
      caseIdsByDefect.set(link.defectId, list);
      caseIds.add(link.testcaseId);
    }

    const facts = await this.caseFacts([...caseIds]);
    return buildEffectiveness(defects, caseIdsByDefect, facts);
  }

  /**
   * 单条用例的可检测性（对齐 benchmark._case_has_assertion）：
   * 当前版本的 test_data 有 data_checks/api_assertions → 有断言；
   * 否则看首个代码产物的当前版本内容里是否有 assert 单词或 expect 调用。
   */
  private async caseFacts(caseIds: number[]): Promise<Map<number, CaseFacts>> {
    const facts = new Map<number, CaseFacts>();
    if (!caseIds.length) return facts;

    const cases = await this.db.testCase.findMany({ where: { id: { in: caseIds } } });
    const versions = await this.db.testCaseVersion.findMany({ where: { testcaseId: { in: caseIds } } });
    const artifacts = await this.db.testCodeArtifact.findMany({
      where: { testcaseId: { in: caseIds } }, orderBy: { id: 'asc' },
    });
    const artifactIds = artifacts.map((a) => a.id);
    const codeVersions = artifactIds.length
      ? await this.db.codeVersion.findMany({ where: { artifactId: { in: artifactIds } } })
      : [];
    const executions = await this.db.executionResult.findMany({ where: { testcaseId: { in: caseIds } } });

    const executed = new Set<number>(executions.map((e) => e.testcaseId));
    const versionByCase = new Map<string, any>();
    for (const v of versions) versionByCase.set(`${v.testcaseId}:${v.versionNo}`, v);
    const codeVersionByArtifact = new Map<string, any>();
    for (const cv of codeVersions) codeVersionByArtifact.set(`${cv.artifactId}:${cv.versionNo}`, cv);
    const firstArtifactByCase = new Map<number, any>();
    for (const a of artifacts) {
      if (!firstArtifactByCase.has(a.testcaseId)) firstArtifactByCase.set(a.testcaseId, a);
    }

    for (const c of cases) {
      const version = versionByCase.get(`${c.id}:${c.currentVersion}`);
      const testData = (version?.testData ?? {}) as Record<string, any>;
      const dataChecks = Array.isArray(testData.data_checks) ? testData.data_checks : [];
      const apiAssertions = Array.isArray(testData.api_assertions) ? testData.api_assertions : [];
      let assertion = dataChecks.length > 0 || apiAssertions.length > 0;

      const artifact = firstArtifactByCase.get(c.id);
      if (!assertion && artifact) {
        const current = codeVersionByArtifact.get(`${artifact.id}:${artifact.currentVersion}`);
        assertion = codeHasAssertion((current?.content as string) || '');
      }

      facts.set(c.id, {
        code: c.code,
        assertion,
        artifact: Boolean(artifact),
        executed: executed.has(c.id),
      });
    }
    return facts;
  }

  // ---------- GET /api/projects/:id/test-plan ----------

  async testPlan(projectId: number) {
    const project = await this.getProjectOr404(projectId);
    const requirements = await this.db.requirement.count({ where: { projectId } });
    const testcases = await this.db.testCase.count({ where: { projectId } });
    const executions = await this.db.executionResult.count({ where: { testcase: { projectId } } });
    // Django: project.iterations.all()[:10] / project.test_plans.all()[:10]（无 Meta.ordering → 主键序）
    const iterations = await this.db.iteration.findMany({
      where: { projectId }, orderBy: { id: 'asc' }, take: 10,
    });
    const plans = await this.db.testPlan.findMany({
      where: { projectId }, orderBy: { id: 'asc' }, take: 10,
    });
    const [unitRun, integrationRun] = await this.levelRuns(projectId);
    const release = await decideRelease(this.db, projectId);

    return buildTestPlan({
      project: {
        id: project.id,
        name: project.name,
        key: project.key,
        ownerUsername: project.owner?.username || '',
      },
      requirements,
      testcases,
      executions,
      // 知识库派生项：ProjectKnowledge 未进 Prisma schema → 空值（键仍在）
      platforms: [],
      capabilities: {},
      iterations,
      plans,
      // Project.gate_enabled / gate_min_coverage 未进 schema → Django 字段默认值
      gateEnabled: false,
      gateMinCoverage: 0.8,
      verdict: release.verdict || '',
      // 与 Django 等价：Django 调用的 risk.ranking 并不存在 → 异常被吞 → risks 恒为 []
      risks: [],
      unitRun,
      integrationRun,
    });
  }

  /**
   * 单元/集成级 JUnit 记录：Prisma 无 TestLevelRun 模型 → 恒无数据。
   * 后续移植：TestLevelRun 进 schema 后改成按 level 查（unit/integration）并取每级最后一条。
   */
  private async levelRuns(_projectId: number): Promise<[TestLevelRunFacts | null, TestLevelRunFacts | null]> {
    void _projectId;
    return [null, null];
  }

  // ---------- GET /api/projects/:id/process-audit ----------

  async processAudit(projectId: number) {
    await this.getProjectOr404(projectId);
    const executions = await this.db.executionResult.count({ where: { testcase: { projectId } } });
    const testcases = await this.db.testCase.count({ where: { projectId } });
    const defects = await this.db.defect.findMany({ where: { projectId } });

    const securityRun = await this.db.securityRun.findFirst({
      where: { projectId }, orderBy: { createdAt: 'desc' },
    });
    const securityHigh = securityRun
      ? asArray<any>(securityRun.findings).filter((f) => f?.severity === 'high').length
      : 0;
    const risks = securityHigh ? [`存在 ${securityHigh} 个高危安全问题`] : [];

    const [unitRun, integrationRun] = await this.levelRuns(projectId);
    return buildProcessAudit({
      // 无 ProjectKnowledge 表（Django 零快照时同样落 missing）
      hasKnowledge: false,
      executions,
      testcases,
      defects: defects.length,
      // 无 CaseReview 表 → 评审数 0
      reviews: 0,
      risks,
      unitRun,
      integrationRun,
    });
  }
}
