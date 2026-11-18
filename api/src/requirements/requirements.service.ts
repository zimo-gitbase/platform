import { Injectable } from '@nestjs/common';
import { Prisma } from '@prisma/client';
import { PrismaService } from '../prisma/prisma.service';
import { LlmService } from '../common/llm';

type Tx = Prisma.TransactionClient;

/**
 * 需求服务（与 Django apps/requirements_mgmt/services.py +
 * apps/traceability/services.py 的 trace_for_requirement / on_requirement_upgraded 对等）：
 * 文档拆分（LLM 语义优先、规则回退）、建需求与版本、导入、升版与影响分析、追溯详情。
 */
@Injectable()
export class RequirementsService {
  constructor(
    private readonly prisma: PrismaService,
    private readonly llm: LlmService,
  ) {}

  /** 对齐 Django apps/core/api.py can_write_project：项目 Owner 或成员角色 owner/admin/tester 可写。 */
  async canWriteProject(user: any, project: any): Promise<boolean> {
    if (project.ownerId === user.id) return true;
    const member = await this.prisma.projectMember.findFirst({
      where: { projectId: project.id, userId: user.id },
    });
    return !!member && ['owner', 'admin', 'tester'].includes(member.role);
  }

  /** 规则拆分：Markdown 按 #{1,3} 标题切分，纯文本按首行起块，切不出结构时整篇一条，不丢内容。 */
  splitRequirementDocument(content: string): Array<{ title: string; content: string }> {
    const lines = content.trim().split(/\r\n|\r|\n/);
    const chunks: Array<{ title: string; body: string }> = [];
    let current: { title: string; body: string } | null = null;
    for (const line of lines) {
      const stripped = line.trim();
      const m = stripped.match(/^#{1,3}\s+(.*)$/);
      if (m) {
        if (current) chunks.push(current);
        current = { title: m[1].trim().slice(0, 300), body: '' };
      } else if (current !== null) {
        current.body += line + '\n';
      } else if (stripped) {
        current = { title: stripped.slice(0, 300), body: '' };
      }
    }
    if (current) chunks.push(current);
    const result = chunks.map((c) => {
      const body = (c.body || '').trim();
      return { title: c.title, content: `${c.title}\n${body}`.trim() };
    });
    return result.filter((r) => r.content);
  }

  /** 大模型语义拆分：按功能/业务边界切分，返回 [{title, content}]；未配置/失败返回 null 走规则拆分。 */
  async llmSplitDocument(content: string): Promise<Array<{ title: string; content: string }> | null> {
    if (!this.llm.configured()) return null;
    const result = await this.llm.chatJson(
      '你是资深需求分析师。把用户给的需求文档按独立功能/业务边界拆成多条需求，' +
        '只输出 JSON 数组，每项 {"title": "需求标题", "content": "该需求的完整内容，保留原文细节"}，不要输出任何其他文字。',
      content.slice(0, 12000),
    );
    if (!Array.isArray(result) || !result.length) return null;
    const chunks: Array<{ title: string; content: string }> = [];
    for (const item of result) {
      if (item && typeof item === 'object' && item.title) {
        chunks.push({
          title: String(item.title).slice(0, 300),
          content: String(item.content || item.title),
        });
      }
    }
    return chunks.length ? chunks : null;
  }

  private async nextRequirementCode(tx: Tx, projectId: number): Promise<string> {
    let n = (await tx.requirement.count({ where: { projectId } })) + 1;
    for (;;) {
      const code = `REQ-${String(n).padStart(3, '0')}`;
      const exists = await tx.requirement.findFirst({ where: { projectId, code } });
      if (!exists) return code;
      n += 1;
    }
  }

  /** 在既有事务里建一条需求 + v1 版本（对应 Django services.create_requirement）。 */
  async createRequirementTx(
    tx: Tx,
    projectId: number,
    title: string,
    content: string,
    opts: {
      userId?: number | null;
      source?: string;
      acceptance?: string;
      iterationId?: number | null;
    } = {},
  ) {
    const req = await tx.requirement.create({
      data: {
        projectId,
        code: await this.nextRequirementCode(tx, projectId),
        title,
        ownerId: opts.userId ?? null,
        iterationId: opts.iterationId ?? null,
        currentVersion: 1,
      },
    });
    await tx.requirementVersion.create({
      data: {
        requirementId: req.id,
        versionNo: 1,
        content,
        acceptanceCriteria: opts.acceptance ?? '',
        source: opts.source ?? 'manual',
        createdById: opts.userId ?? null,
      },
    });
    return req;
  }

  /** 手工创建（独立事务）。 */
  async createRequirement(
    projectId: number,
    title: string,
    content: string,
    user: any,
    acceptance = '',
  ) {
    return this.prisma.$transaction((tx) =>
      this.createRequirementTx(tx, projectId, title, content, {
        userId: user?.id ?? null,
        acceptance,
      }),
    );
  }

  /** 文档导入：先落 RequirementDocument，拆分后逐条建需求，最后回填 file_ref=inline:<docId>。 */
  async importDocument(project: any, title: string, content: string, user: any) {
    return this.prisma.$transaction(async (tx) => {
      const doc = await tx.requirementDocument.create({
        data: { projectId: project.id, title },
      });
      let chunks = await this.llmSplitDocument(content);
      let source = 'import';
      if (chunks === null) {
        chunks = this.splitRequirementDocument(content);
      } else {
        source = 'llm_import';
      }
      const created = [];
      for (const chunk of chunks) {
        created.push(
          await this.createRequirementTx(tx, project.id, chunk.title, chunk.content, {
            userId: user?.id ?? null,
            source,
          }),
        );
      }
      await tx.requirementDocument.update({
        where: { id: doc.id },
        data: { fileRef: `inline:${doc.id}` },
      });
      return created;
    });
  }

  /** 需求升版：新增不可变版本 + 更新当前版本号 + 触发影响分析（同一事务）。 */
  async upgradeRequirement(req: any, content: string, user: any, changeNote = '') {
    const newNo = req.currentVersion + 1;
    await this.prisma.$transaction(async (tx) => {
      await tx.requirementVersion.create({
        data: {
          requirementId: req.id,
          versionNo: newNo,
          content,
          source: 'edit',
          changeNote,
          createdById: user?.id ?? null,
        },
      });
      await tx.requirement.update({
        where: { id: req.id },
        data: { currentVersion: newNo },
      });
      await this.onRequirementUpgraded(tx, req, newNo);
    });
    return { ...req, currentVersion: newNo };
  }

  /** 影响分析（traceability.services.on_requirement_upgraded）：
   * 关联用例 active→needs_review 且代码产物标 stale，开放状态的关联缺陷登记待核查，
   * 汇总落一条 ImpactAnalysis(trigger_type=requirement_upgraded)。 */
  private async onRequirementUpgraded(tx: Tx, req: any, newVersionNo: number) {
    const affected: any[] = [];
    const seenCases = new Set<number>();
    const links = await tx.requirementCaseLink.findMany({
      where: { requirementId: req.id },
      orderBy: { id: 'asc' },
      include: { testcase: true },
    });
    for (const link of links) {
      const c = link.testcase;
      if (seenCases.has(c.id)) continue;
      seenCases.add(c.id);
      if (c.status === 'active') {
        await tx.testCase.update({ where: { id: c.id }, data: { status: 'needs_review' } });
      }
      affected.push({
        type: 'testcase',
        id: c.id,
        code: c.code,
        action: 'review_and_rerun',
        assignee_id: c.maintainerId ?? null,
      });
      const arts = await tx.testCodeArtifact.findMany({
        where: { testcaseId: c.id },
        orderBy: { id: 'asc' },
      });
      for (const art of arts) {
        if (art.status !== 'stale') {
          await tx.testCodeArtifact.update({ where: { id: art.id }, data: { status: 'stale' } });
        }
        affected.push({ type: 'code', id: art.id, action: 'regenerate_or_confirm' });
      }
    }
    const dlinks = await tx.requirementDefectLink.findMany({
      where: { requirementId: req.id },
      orderBy: { id: 'asc' },
      include: { defect: true },
    });
    for (const dlink of dlinks) {
      if (!['closed', 'verified'].includes(dlink.defect.status)) {
        affected.push({
          type: 'defect',
          id: dlink.defect.id,
          code: dlink.defect.code,
          action: 'check_impact_of_requirement_change',
        });
      }
    }
    return tx.impactAnalysis.create({
      data: {
        projectId: req.projectId,
        triggerType: 'requirement_upgraded',
        triggerRef: `${req.code} v${newVersionNo}`,
        affected,
      },
    });
  }

  /** 需求追溯详情（traceability.services.trace_for_requirement 的返回形状）。 */
  async traceForRequirement(req: any) {
    const caseLinks = await this.prisma.requirementCaseLink.findMany({
      where: { requirementId: req.id },
      orderBy: { id: 'asc' },
      include: { testcase: true },
    });
    const cases: any[] = [];
    const seen = new Set<number>();
    for (const link of caseLinks) {
      if (seen.has(link.testcaseId)) continue;
      seen.add(link.testcaseId);
      const c = link.testcase;
      cases.push({
        id: c.id,
        code: c.code,
        title: c.title,
        kind: c.kind,
        status: c.status,
        version: c.currentVersion,
        linked_requirement_version: link.requirementVersion,
      });
    }
    const defectLinks = await this.prisma.requirementDefectLink.findMany({
      where: { requirementId: req.id },
      orderBy: { id: 'asc' },
      include: { defect: true },
    });
    const defects: any[] = [];
    const seenD = new Set<number>();
    for (const link of defectLinks) {
      if (seenD.has(link.defectId)) continue;
      seenD.add(link.defectId);
      const d = link.defect;
      defects.push({
        id: d.id,
        code: d.code,
        title: d.title,
        status: d.status,
        requirement_version: link.requirementVersion,
      });
    }
    const versions = await this.prisma.requirementVersion.findMany({
      where: { requirementId: req.id },
      orderBy: { versionNo: 'asc' },
    });
    return {
      id: req.id,
      project_id: req.projectId,
      code: req.code,
      title: req.title,
      current_version: req.currentVersion,
      status: req.status,
      versions: versions.map((v) => ({
        version_no: v.versionNo,
        content: v.content,
        source: v.source,
        change_note: v.changeNote,
      })),
      testcases: cases,
      defects,
    };
  }
}
