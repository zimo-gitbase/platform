import { Injectable } from '@nestjs/common';
import { PrismaService } from '../prisma/prisma.service';
import { ApiError } from '../common/api-exception.filter';

/** 对 Django get_object_or_404 + ApiErrorMiddleware 的统一 404 文案。 */
export const NOT_FOUND_MESSAGE = '资源不存在：请检查 ID 是否正确';

export function notFound(): ApiError {
  return new ApiError(NOT_FOUND_MESSAGE, 404);
}

/** 路径参数转整数 ID；Django 的 <int:> 转换器不匹配非整数时直接 404，这里对齐。 */
export function parseId(raw: string): number {
  const n = Number(raw);
  if (!Number.isInteger(n)) throw notFound();
  return n;
}

@Injectable()
export class TestcasesService {
  constructor(private readonly prisma: PrismaService) {}

  async getProjectOr404(projectId: number) {
    const project = await this.prisma.project.findUnique({ where: { id: projectId } });
    if (!project) throw notFound();
    return project;
  }

  /** 用例列表：Django order_by("code")。 */
  async listTestcases(projectId: number) {
    await this.getProjectOr404(projectId);
    const rows = await this.prisma.testCase.findMany({
      where: { projectId }, orderBy: { code: 'asc' },
    });
    return {
      testcases: rows.map((c) => ({
        id: c.id, code: c.code, title: c.title, kind: c.kind,
        current_version: c.currentVersion, status: c.status,
      })),
    };
  }

  /**
   * 创建用例（对等 Django services.create_testcase，事务内完成）：
   * 编号 TC-NNN 按项目内计数顺延找空位；建用例 + v1 版本（source=manual、status=active）；
   * 带 requirement 时写 RequirementCaseLink（挂需求当前版本 ↔ 用例版本 1）。
   */
  async createTestcase(projectId: number, data: any, operator: any) {
    const project = await this.getProjectOr404(projectId);
    if (!data.title) throw new ApiError('title 必填');
    let requirement: any = null;
    if (data.requirement_id) {
      requirement = await this.prisma.requirement.findFirst({
        where: { id: Number(data.requirement_id), projectId: project.id },
      });
      if (!requirement) throw notFound();
    }
    const kind = data.kind !== undefined ? data.kind : 'api';
    const steps = data.steps !== undefined ? data.steps : [];
    const preconditions = data.preconditions !== undefined ? data.preconditions : '';
    const created = await this.prisma.$transaction(async (tx) => {
      let n = (await tx.testCase.count({ where: { projectId: project.id } })) + 1;
      const fmt = (v: number) => `TC-${String(v).padStart(3, '0')}`;
      while (await tx.testCase.findFirst({ where: { projectId: project.id, code: fmt(n) } })) n++;
      const testcase = await tx.testCase.create({
        data: {
          projectId: project.id, code: fmt(n), title: String(data.title), kind: String(kind),
          maintainerId: operator.id, currentVersion: 1, status: 'active',
        },
      });
      await tx.testCaseVersion.create({
        data: {
          testcaseId: testcase.id, versionNo: 1, preconditions: String(preconditions ?? ''),
          steps, testData: {}, source: 'manual', createdById: operator.id,
        },
      });
      if (requirement) {
        await tx.requirementCaseLink.create({
          data: {
            requirementId: requirement.id, requirementVersion: requirement.currentVersion,
            testcaseId: testcase.id, testcaseVersion: 1, createdById: operator.id,
          },
        });
      }
      return testcase;
    });
    return { id: created.id, code: created.code, version: created.currentVersion };
  }

  /** 用例详情：对等 Django traceability.services.trace_for_testcase 的返回结构。 */
  async testcaseTrace(caseId: number) {
    const testcase = await this.prisma.testCase.findUnique({ where: { id: caseId } });
    if (!testcase) throw notFound();
    const reqLinks = await this.prisma.requirementCaseLink.findMany({
      where: { testcaseId: testcase.id }, include: { requirement: true }, orderBy: { id: 'asc' },
    });
    const requirements = reqLinks.map((link) => ({
      id: link.requirement.id, code: link.requirement.code, title: link.requirement.title,
      requirement_version: link.requirementVersion, testcase_version: link.testcaseVersion,
    }));
    const defectLinks = await this.prisma.caseDefectLink.findMany({
      where: { testcaseId: testcase.id }, include: { defect: true }, orderBy: { id: 'asc' },
    });
    const seen = new Set<number>();
    const defects: Array<Record<string, unknown>> = [];
    for (const link of defectLinks) {
      if (seen.has(link.defectId)) continue;
      seen.add(link.defectId);
      defects.push({
        id: link.defect.id, code: link.defect.code,
        title: link.defect.title, status: link.defect.status,
      });
    }
    const artifacts = await this.prisma.testCodeArtifact.findMany({
      where: { testcaseId: testcase.id }, orderBy: { id: 'asc' },
    });
    const codeArtifacts = artifacts.map((a) => ({
      id: a.id, kind: a.kind, file_path: a.filePath,
      current_version: a.currentVersion, status: a.status,
    }));
    return {
      id: testcase.id, project_id: testcase.projectId, code: testcase.code, title: testcase.title,
      kind: testcase.kind, status: testcase.status, current_version: testcase.currentVersion,
      requirements, defects, code_artifacts: codeArtifacts,
    };
  }
}
