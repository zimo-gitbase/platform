import { Injectable } from '@nestjs/common';
import type { TestCase, User } from '@prisma/client';
import { PrismaService } from '../prisma/prisma.service';
import { ApiError } from '../common/api-exception.filter';
import { DefectsService } from '../defects/defects.service';
import { evidenceOf, runArtifactCode } from './code-runner';
import { fetchTrace } from './runner-client';
import { FlakyService } from './flaky';
import { PlansService } from './plans.service';

export const NOT_FOUND = '资源不存在：请检查 ID 是否正确';

/** 执行域服务：单用例即时执行与 trace 下载（移植 Django apps/executions/views.py 对应部分）。 */
@Injectable()
export class ExecutionsService {
  constructor(
    private readonly prisma: PrismaService,
    private readonly defects: DefectsService,
    private readonly flaky: FlakyService,
    private readonly plans: PlansService,
  ) {}

  async findCaseOr404(caseId: number): Promise<TestCase> {
    const tc = Number.isInteger(caseId)
      ? await this.prisma.testCase.findUnique({ where: { id: caseId } })
      : null;
    if (!tc) throw new ApiError(NOT_FOUND, 404);
    return tc;
  }

  /** 执行一条用例的当前代码版本；失败自动建 BUG 并挂钩（免审批）。Flaky 命中时隔离不建 BUG。 */
  async runTestcase(caseId: number, body: any, operator: User): Promise<Record<string, unknown>> {
    const tc = await this.findCaseOr404(caseId);
    const artifact = await this.prisma.testCodeArtifact.findFirst({
      where: { testcaseId: tc.id }, orderBy: { id: 'asc' },
    });
    if (!artifact) throw new ApiError('该用例尚未生成代码，请先一键生成代码', 409);
    const current = await this.prisma.codeVersion.findUnique({
      where: { artifactId_versionNo: { artifactId: artifact.id, versionNo: artifact.currentVersion } },
    });
    if (!current) throw new Error(`代码产物 ${artifact.id} 的当前版本 ${artifact.currentVersion} 不存在`);
    let plan = await this.prisma.testPlan.findFirst({
      where: { projectId: tc.projectId, name: '即时执行' }, orderBy: { id: 'asc' },
    });
    if (!plan) {
      plan = await this.prisma.testPlan.create({
        data: { projectId: tc.projectId, name: '即时执行', snapshot: {} },
      });
    }
    const isFlaky = (await this.flaky.flakyCaseIds(tc.projectId)).has(tc.id); // 以本次执行之前的历史判定
    const run = await this.prisma.executionRun.create({
      data: { planId: plan.id, status: 'running', environment: body?.environment ?? 'test' },
    });
    const outcome = await runArtifactCode(artifact, current.content, body?.base_url ?? '');
    const reqRefs = await this.plans.requirementRefs(tc.id);
    const status = outcome.skipped ? 'skipped' : (outcome.passed ? 'passed' : 'failed');
    const result = await this.prisma.executionResult.create({
      data: {
        runId: run.id, testcaseId: tc.id, testcaseVersion: tc.currentVersion,
        codeVersion: artifact.currentVersion, requirementRefs: reqRefs,
        status, evidence: evidenceOf(outcome) as any,
      },
    });
    await this.prisma.executionRun.update({ where: { id: run.id }, data: { status: 'finished' } });
    const payload: Record<string, unknown> = {
      result_id: result.id,
      status: result.status,
      testcase_version: tc.currentVersion,
      code_version: artifact.currentVersion,
      engine: outcome.engine ?? 'pytest',
      flaky: isFlaky,
      requirement_refs: reqRefs,
      auto_provisioned: !!outcome.auto_provisioned,
    };
    if (result.status === 'failed' && isFlaky) {
      payload.flaky_note = '该用例历史结果存在翻转（flaky），本次失败已隔离：不自动建 BUG，结果照实记录';
    }
    if (result.status === 'failed' && !isFlaky) {
      const project = await this.prisma.project.findUnique({ where: { id: tc.projectId } });
      const { defect, created, fingerprint } = await this.defects.autoCreate({
        project: project as NonNullable<typeof project>, testcase: tc, executionResult: result,
        title: `用例 ${tc.code}《${tc.title}》执行失败`,
        description: outcome.output.slice(0, 2000), user: operator,
      });
      payload.defect = { id: defect.id, code: defect.code, created, fingerprint };
    }
    return payload;
  }

  /** 下载某条执行结果的 Playwright trace（仅 TS 执行的结果有）。 */
  async getTrace(resultId: number): Promise<{ blob: Buffer; filename: string }> {
    const result = Number.isInteger(resultId)
      ? await this.prisma.executionResult.findUnique({ where: { id: resultId } })
      : null;
    if (!result) throw new ApiError(NOT_FOUND, 404);
    const jobId = ((result.evidence ?? {}) as Record<string, unknown>).runner_job_id as string ?? '';
    if (!jobId) throw new ApiError('该执行结果没有 trace 产物（仅 TS 执行生成）', 404);
    const blob = await fetchTrace(jobId);
    if (!blob) throw new ApiError('trace 产物已不可用（执行服务未配置或任务已清理）', 404);
    return { blob, filename: `trace-result-${resultId}.zip` };
  }
}
