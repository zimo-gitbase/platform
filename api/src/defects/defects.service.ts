import { Injectable } from '@nestjs/common';
import { createHash } from 'crypto';
import type { Defect, ExecutionResult, Project, TestCase, User } from '@prisma/client';
import { PrismaService } from '../prisma/prisma.service';
import { ApiError } from '../common/api-exception.filter';
import { TraceabilityService } from '../traceability/traceability.service';
import { SuggestionsService } from './suggestions';

/** 缺陷状态全集（与 Django Defect.status choices 同序，报错文案按 Python 列表字面量拼装）。 */
export const DEFECT_STATUSES = ['new', 'assigned', 'fixing', 'fixed', 'verified', 'closed', 'reopened'];

const NOT_FOUND = '资源不存在：请检查 ID 是否正确';

export interface AutoCreateArgs {
  project: Project;
  testcase: TestCase;
  executionResult?: ExecutionResult | null;
  title: string;
  description?: string;
  user?: User | null;
}

export interface AutoCreateResult {
  defect: Defect;
  created: boolean;
  fingerprint: string;
}

/**
 * 缺陷服务——与 Django apps/defects/{views,services}.py 对等。
 * 提交免审批（Steven 2026-11-13 决策）；失败自动建 BUG 按标题去重 + 指纹标识。
 */
@Injectable()
export class DefectsService {
  constructor(
    private readonly prisma: PrismaService,
    private readonly traceability: TraceabilityService,
    private readonly suggestions: SuggestionsService,
  ) {}

  async findProjectOr404(projectId: number): Promise<Project> {
    const project = Number.isInteger(projectId)
      ? await this.prisma.project.findUnique({ where: { id: projectId } })
      : null;
    if (!project) throw new ApiError(NOT_FOUND, 404);
    return project;
  }

  async findDefectOr404(defectId: number): Promise<Defect> {
    const defect = Number.isInteger(defectId)
      ? await this.prisma.defect.findUnique({ where: { id: defectId } })
      : null;
    if (!defect) throw new ApiError(NOT_FOUND, 404);
    return defect;
  }

  /** GET /api/projects/:projectId/defects/ ——按 code 升序（Django 显式 order_by("code")）。 */
  async listProjectDefects(projectId: number): Promise<{ defects: Array<Record<string, unknown>> }> {
    const rows = await this.prisma.defect.findMany({
      where: { projectId }, orderBy: { code: 'asc' },
    });
    return {
      defects: rows.map((d) => ({
        id: d.id, code: d.code, title: d.title, status: d.status,
        severity: d.severity, assignee_id: d.assigneeId,
      })),
    };
  }

  /** GET /api/defects/:defectId/ ——追溯视图 + 修复建议（LLM 优先、失败回退规则）。 */
  async detail(defectId: number): Promise<Record<string, unknown>> {
    const defect = await this.findDefectOr404(defectId);
    const data = await this.traceability.traceForDefect(defect);
    data.fix_suggestion = await this.suggestions.buildFixSuggestion(defect);
    return data;
  }

  /** POST /api/defects/:defectId/assign ——指派并落 AssignmentHistory；new 状态自动转 assigned。 */
  async assign(defectId: number, body: any, operator: User): Promise<Record<string, unknown>> {
    const defect = await this.findDefectOr404(defectId);
    const username = body?.assignee;
    if (!username) throw new ApiError('assignee 必填：目标成员用户名');
    // 对等 Django get_or_create(username)：不存在则新建（密码为空字符串，与 Django 默认一致）
    const createData: Record<string, unknown> = { username: String(username) };
    createData['password'] = '';
    const target = await this.prisma.user.upsert({
      where: { username: String(username) },
      create: createData as any,
      update: {},
    });
    await this.prisma.assignmentHistory.create({
      data: {
        defectId: defect.id, fromUserId: defect.assigneeId,
        toUserId: target.id, changedById: operator.id,
      },
    });
    const status = defect.status === 'new' ? 'assigned' : defect.status;
    const updated = await this.prisma.defect.update({
      where: { id: defect.id }, data: { assigneeId: target.id, status },
    });
    return { id: updated.id, assignee: target.username, status: updated.status };
  }

  /** POST /api/defects/:defectId/status ——状态流转：每次变更生成一个 DefectVersion 快照并升版。 */
  async changeStatus(defectId: number, body: any, operator: User): Promise<Record<string, unknown>> {
    const defect = await this.findDefectOr404(defectId);
    const newStatus = body?.status;
    if (!DEFECT_STATUSES.includes(newStatus)) {
      const options = DEFECT_STATUSES.map((s) => `'${s}'`).join(', ');
      throw new ApiError(`status 非法，可选：[${options}]`);
    }
    const note: string | undefined = body?.note ?? undefined;
    const newNo = defect.currentVersion + 1;
    await this.prisma.$transaction([
      this.prisma.defectVersion.create({
        data: {
          defectId: defect.id, versionNo: newNo,
          description: note ?? `状态变更为 ${newStatus}`,
          reproduceSteps: [],
          statusSnapshot: newStatus, changeNote: note ?? '',
          createdById: operator.id,
        },
      }),
      this.prisma.defect.update({
        where: { id: defect.id }, data: { status: newStatus, currentVersion: newNo },
      }),
    ]);
    return { id: defect.id, status: newStatus, version: newNo };
  }

  /**
   * POST /api/defects/:defectId/submit-external ——提交外部缺陷系统（免审批）。
   * 未配置 BUG_SYSTEM_API_URL 时明确 409、不假装成功（既有行为，必须保留）。
   */
  async submitExternal(defectId: number): Promise<Record<string, unknown>> {
    const defect = await this.findDefectOr404(defectId);
    const url = process.env.BUG_SYSTEM_API_URL || '';
    if (!url) {
      throw new ApiError(
        '未配置外部缺陷系统：请设置环境变量 BUG_SYSTEM_API_URL（及 BUG_SYSTEM_API_TOKEN），当前 BUG 仅保存在平台内',
        409,
      );
    }
    const version = await this.prisma.defectVersion.findFirst({
      where: { defectId: defect.id }, orderBy: { versionNo: 'desc' },
    });
    const payload = {
      title: defect.title, code: defect.code, severity: defect.severity,
      status: defect.status, description: version?.description ?? '',
    };
    try {
      const resp = await fetch(url, {
        method: 'POST',
        headers: {
          Authorization: `Bearer ${process.env.BUG_SYSTEM_API_TOKEN || ''}`,
          'Content-Type': 'application/json',
        },
        body: JSON.stringify(payload),
        signal: AbortSignal.timeout(15000),
      });
      if (!resp.ok) throw new Error(`HTTP ${resp.status} ${resp.statusText}`);
      let bodyJson: any = {};
      if ((resp.headers.get('content-type') || '').startsWith('application/json')) {
        try {
          bodyJson = await resp.json();
        } catch {
          bodyJson = {};
        }
      }
      const updated = await this.prisma.defect.update({
        where: { id: defect.id },
        data: { externalSystem: 'bug_system_api', externalId: String(bodyJson?.id ?? '') },
      });
      return { submitted: true, external_id: updated.externalId };
    } catch (err) {
      throw new ApiError(
        `外部缺陷系统提交失败：${err instanceof Error ? err.message : String(err)}`, 502,
      );
    }
  }

  /** 指纹：sha256("project:testcase:title") 前 32 位，与 Django defects/services.py 一致。 */
  fingerprint(projectId: number, testcaseId: number, title: string): string {
    return createHash('sha256').update(`${projectId}:${testcaseId}:${title}`, 'utf8').digest('hex').slice(0, 32);
  }

  private async nextCode(tx: any, projectId: number): Promise<string> {
    let count = (await tx.defect.count({ where: { projectId } })) + 1;
    for (;;) {
      const code = `BUG-${String(count).padStart(3, '0')}`;
      const exists = await tx.defect.findFirst({ where: { projectId, code }, select: { id: true } });
      if (!exists) return code;
      count += 1;
    }
  }

  /**
   * 失败自动建 BUG（对等 Django create_defect_from_failure，事务内执行）：
   * 同项目同标题且未关闭/未验证的缺陷已存在则复用（created=false），否则新建并写 v1 版本；
   * 无论新建与否都补齐 用例↔缺陷 链接与 需求↔缺陷 直连快照（get_or_create 语义）。
   */
  async autoCreate(args: AutoCreateArgs): Promise<AutoCreateResult> {
    const { project, testcase } = args;
    const title = args.title;
    const description = args.description ?? '';
    const user = args.user ?? null;
    const fp = this.fingerprint(project.id, testcase.id, title);
    const result = await this.prisma.$transaction(async (tx) => {
      let defect = await tx.defect.findFirst({
        where: { projectId: project.id, title, status: { notIn: ['closed', 'verified'] } },
        orderBy: { id: 'asc' },
      });
      let created = false;
      if (!defect) {
        defect = await tx.defect.create({
          data: {
            projectId: project.id, code: await this.nextCode(tx, project.id), title,
            reporterId: user?.id ?? null,
            assigneeId: testcase.maintainerId ?? user?.id ?? null,
            iterationFoundId: testcase.iterationId ?? null,
            currentVersion: 1,
          },
        });
        await tx.defectVersion.create({
          data: {
            defectId: defect.id, versionNo: 1,
            description: description || title,
            reproduceSteps: [
              `执行用例 ${testcase.code} v${testcase.currentVersion}`,
              '查看执行证据',
              '实际结果与预期不符',
            ],
            statusSnapshot: 'new', createdById: user?.id ?? null,
          },
        });
        created = true;
      }
      const existingCaseLink = await tx.caseDefectLink.findFirst({
        where: { testcaseId: testcase.id, defectId: defect.id }, select: { id: true },
      });
      if (!existingCaseLink) {
        await tx.caseDefectLink.create({
          data: {
            testcaseId: testcase.id, defectId: defect.id,
            testcaseVersion: testcase.currentVersion,
            executionResultId: args.executionResult?.id ?? null,
          },
        });
      }
      const reqLinks = await tx.requirementCaseLink.findMany({
        where: { testcaseId: testcase.id }, orderBy: { id: 'asc' },
      });
      for (const link of reqLinks) {
        const existing = await tx.requirementDefectLink.findFirst({
          where: { requirementId: link.requirementId, defectId: defect.id }, select: { id: true },
        });
        if (!existing) {
          await tx.requirementDefectLink.create({
            data: {
              requirementId: link.requirementId, defectId: defect.id,
              requirementVersion: link.requirementVersion, viaTestcaseId: testcase.id,
            },
          });
        }
      }
      return { defect, created };
    });
    return { defect: result.defect, created: result.created, fingerprint: fp };
  }
}
