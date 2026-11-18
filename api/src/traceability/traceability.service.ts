import { Injectable } from '@nestjs/common';
import type { Defect, ImpactAnalysis, Prisma, Requirement, TestCase } from '@prisma/client';
import { PrismaService } from '../prisma/prisma.service';

/**
 * 追溯查询与影响分析——与 Django apps/traceability/services.py 对等：
 * 需求 <-> 用例 <-> BUG 三向可达。链接表迭代一律按 id 升序（Django 默认 pk 序），
 * RequirementVersion 按 versionNo 升序（Django Meta.ordering 已丢弃，查询层补回）。
 */
@Injectable()
export class TraceabilityService {
  constructor(private readonly prisma: PrismaService) {}

  /** 需求升版的影响扩散：关联用例转待复核、代码产物转 stale、未关闭缺陷列入清单。 */
  async onRequirementUpgraded(requirement: Requirement, newVersionNo: number): Promise<ImpactAnalysis> {
    const affected: Array<Record<string, unknown>> = [];
    const seenCases = new Set<number>();
    const links = await this.prisma.requirementCaseLink.findMany({
      where: { requirementId: requirement.id }, orderBy: { id: 'asc' }, include: { testcase: true },
    });
    for (const link of links) {
      const tc = link.testcase;
      if (seenCases.has(tc.id)) continue;
      seenCases.add(tc.id);
      if (tc.status === 'active') {
        await this.prisma.testCase.update({ where: { id: tc.id }, data: { status: 'needs_review' } });
      }
      affected.push({
        type: 'testcase', id: tc.id, code: tc.code,
        action: 'review_and_rerun', assignee_id: tc.maintainerId,
      });
      const artifacts = await this.prisma.testCodeArtifact.findMany({
        where: { testcaseId: tc.id }, orderBy: { id: 'asc' },
      });
      for (const art of artifacts) {
        if (art.status !== 'stale') {
          await this.prisma.testCodeArtifact.update({ where: { id: art.id }, data: { status: 'stale' } });
        }
        affected.push({ type: 'code', id: art.id, action: 'regenerate_or_confirm' });
      }
    }
    const dlinks = await this.prisma.requirementDefectLink.findMany({
      where: { requirementId: requirement.id }, orderBy: { id: 'asc' }, include: { defect: true },
    });
    for (const dlink of dlinks) {
      if (!['closed', 'verified'].includes(dlink.defect.status)) {
        affected.push({
          type: 'defect', id: dlink.defect.id, code: dlink.defect.code,
          action: 'check_impact_of_requirement_change',
        });
      }
    }
    return this.prisma.impactAnalysis.create({
      data: {
        projectId: requirement.projectId, triggerType: 'requirement_upgraded',
        triggerRef: `${requirement.code} v${newVersionNo}`, affected: affected as Prisma.InputJsonValue,
      },
    });
  }

  async traceForRequirement(req: Requirement): Promise<Record<string, unknown>> {
    const caseLinks = await this.prisma.requirementCaseLink.findMany({
      where: { requirementId: req.id }, orderBy: { id: 'asc' }, include: { testcase: true },
    });
    const cases: Array<Record<string, unknown>> = [];
    const seen = new Set<number>();
    for (const link of caseLinks) {
      if (seen.has(link.testcaseId)) continue;
      seen.add(link.testcaseId);
      const c = link.testcase;
      cases.push({
        id: c.id, code: c.code, title: c.title, kind: c.kind, status: c.status,
        version: c.currentVersion, linked_requirement_version: link.requirementVersion,
      });
    }
    const defectLinks = await this.prisma.requirementDefectLink.findMany({
      where: { requirementId: req.id }, orderBy: { id: 'asc' }, include: { defect: true },
    });
    const defects: Array<Record<string, unknown>> = [];
    const seenD = new Set<number>();
    for (const link of defectLinks) {
      if (seenD.has(link.defectId)) continue;
      seenD.add(link.defectId);
      const d = link.defect;
      defects.push({
        id: d.id, code: d.code, title: d.title, status: d.status,
        requirement_version: link.requirementVersion,
      });
    }
    const versions = await this.prisma.requirementVersion.findMany({
      where: { requirementId: req.id }, orderBy: { versionNo: 'asc' },
    });
    return {
      id: req.id, project_id: req.projectId, code: req.code, title: req.title,
      current_version: req.currentVersion, status: req.status,
      versions: versions.map((v) => ({
        version_no: v.versionNo, content: v.content, source: v.source, change_note: v.changeNote,
      })),
      testcases: cases, defects,
    };
  }

  async traceForTestcase(tc: TestCase): Promise<Record<string, unknown>> {
    const reqLinks = await this.prisma.requirementCaseLink.findMany({
      where: { testcaseId: tc.id }, orderBy: { id: 'asc' }, include: { requirement: true },
    });
    const reqs = reqLinks.map((link) => ({
      id: link.requirement.id, code: link.requirement.code, title: link.requirement.title,
      requirement_version: link.requirementVersion, testcase_version: link.testcaseVersion,
    }));
    const defectLinks = await this.prisma.caseDefectLink.findMany({
      where: { testcaseId: tc.id }, orderBy: { id: 'asc' }, include: { defect: true },
    });
    const defects: Array<Record<string, unknown>> = [];
    const seen = new Set<number>();
    for (const link of defectLinks) {
      if (seen.has(link.defectId)) continue;
      seen.add(link.defectId);
      const d = link.defect;
      defects.push({ id: d.id, code: d.code, title: d.title, status: d.status });
    }
    const artifacts = await this.prisma.testCodeArtifact.findMany({
      where: { testcaseId: tc.id }, orderBy: { id: 'asc' },
    });
    return {
      id: tc.id, project_id: tc.projectId, code: tc.code, title: tc.title, kind: tc.kind,
      status: tc.status, current_version: tc.currentVersion,
      requirements: reqs, defects,
      code_artifacts: artifacts.map((a) => ({
        id: a.id, kind: a.kind, file_path: a.filePath,
        current_version: a.currentVersion, status: a.status,
      })),
    };
  }

  async traceForDefect(defect: Defect): Promise<Record<string, unknown>> {
    const reqLinks = await this.prisma.requirementDefectLink.findMany({
      where: { defectId: defect.id }, orderBy: { id: 'asc' }, include: { requirement: true },
    });
    const reqs = reqLinks.map((link) => ({
      id: link.requirement.id, code: link.requirement.code, title: link.requirement.title,
      requirement_version: link.requirementVersion,
    }));
    const caseLinks = await this.prisma.caseDefectLink.findMany({
      where: { defectId: defect.id }, orderBy: { id: 'asc' }, include: { testcase: true },
    });
    const cases: Array<Record<string, unknown>> = [];
    const seen = new Set<number>();
    for (const link of caseLinks) {
      if (seen.has(link.testcaseId)) continue;
      seen.add(link.testcaseId);
      const c = link.testcase;
      cases.push({ id: c.id, code: c.code, title: c.title, testcase_version: link.testcaseVersion });
    }
    return {
      id: defect.id, project_id: defect.projectId, code: defect.code, title: defect.title,
      status: defect.status, severity: defect.severity,
      assignee_id: defect.assigneeId, reporter_id: defect.reporterId,
      current_version: defect.currentVersion,
      requirements: reqs, testcases: cases,
    };
  }

  async buildMatrix(project: { id: number }): Promise<Record<string, unknown>> {
    const requirements = await this.prisma.requirement.findMany({
      where: { projectId: project.id }, orderBy: { code: 'asc' },
    });
    const rows: Array<Record<string, unknown>> = [];
    for (const req of requirements) {
      const trace = await this.traceForRequirement(req);
      const testcases = trace.testcases as Array<unknown>;
      const defects = trace.defects as Array<unknown>;
      rows.push({
        requirement: { id: req.id, code: req.code, title: req.title, version: req.currentVersion },
        testcase_count: testcases.length, defect_count: defects.length,
        testcases, defects, covered: testcases.length > 0,
      });
    }
    const projectDefects = await this.prisma.defect.findMany({
      where: { projectId: project.id }, orderBy: { id: 'asc' },
      include: { requirementLinks: { select: { id: true } } },
    });
    const orphanDefects = projectDefects
      .filter((d) => d.requirementLinks.length === 0)
      .map((d) => ({ id: d.id, code: d.code, title: d.title }));
    const total = rows.length;
    const covered = rows.filter((r) => r.covered).length;
    return {
      rows, orphan_defects: orphanDefects,
      coverage: { requirements: total, covered, rate: total ? covered / total : 0.0 },
    };
  }
}
