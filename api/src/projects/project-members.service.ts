/**
 * 项目成员域服务：原生移植 Django apps/projects/views.py::project_members_view。
 *
 * 契约（逐字对齐 Django）：
 *   GET    → {members:[{user_id,username,role}], can_manage, owner}
 *            非成员且无管理权 → 403「无权查看该项目成员」
 *   POST   → {user_id,username,role,created}；新建 201 / 更新 200
 *            role ∉ ROLE_CHOICES → 400「role 不合法」；用户不存在 → 404「用户不存在：<name>」
 *   DELETE → {removed}；移除 owner → 400「不能移除项目 Owner」；非成员 → 404「该用户不是项目成员」
 *   写操作无管理权 → 403「只有 Owner/管理员可以管理成员」
 *
 * 管理权口径（与 Django 完全一致）：
 *   project.owner_id == operator.id
 *   or operator.is_superuser                 （Prisma: User.isSuperuser）
 *   or 操作者有 ProjectMember 且 role ∈ {owner, admin}
 *
 * 只依赖 ProjectMembersDb（见 ./project-members.db.ts），校验脚本可注入 fake。
 */
import { Injectable } from '@nestjs/common';
import { PrismaService } from '../prisma/prisma.service';
import { ApiError } from '../common/api-exception.filter';
import { notFound } from '../testcases/testcases.service';
import { ProjectMembersDb } from './project-members.db';

/** Django ProjectMember.ROLE_CHOICES 的顺序与取值。 */
export const ROLE_CHOICES = ['owner', 'admin', 'tester', 'developer', 'viewer'] as const;
export const ROLE_LABELS: Record<string, string> = {
  owner: 'Owner', admin: '管理员', tester: '测试', developer: '开发', viewer: '只读',
};

/** Django `x or 0` 的真值口径（空串/None/False/0/空容器为假）。 */
export function pyOrZero(v: any): any {
  if (v === null || v === undefined || v === false || v === 0 || v === '') return 0;
  if (Array.isArray(v)) return v.length > 0 ? v : 0;
  if (typeof v === 'object') return Object.keys(v).length > 0 ? v : 0;
  return v;
}

/** Django `str(x or "")` + `.strip()`：假值 → 空串。 */
export function pyStr(v: any): string {
  const truthy = pyOrZero(v);
  if (truthy === 0) return '';
  return String(truthy);
}

/** Django `int(x or 0)`：非整数文本走 ValueError → ApiErrorMiddleware 的 500 口径。 */
export function pyInt(v: any): number {
  const raw = pyOrZero(v);
  if (raw === true) return 1; // Python int(True) === 1
  if (typeof raw === 'number') {
    if (!Number.isFinite(raw)) throw new ApiError('服务器内部错误：cannot convert float NaN to integer', 500);
    return Math.trunc(raw);
  }
  const text = String(raw).trim();
  if (!/^[+-]?\d+$/.test(text)) {
    throw new ApiError(`服务器内部错误：invalid literal for int() with base 10: '${String(raw)}'`, 500);
  }
  return parseInt(text, 10);
}

/** Django current_operator + TokenAuthMiddleware：没有操作者 = 未登录，403。 */
function requireOperator(operator: any): any {
  if (!operator || typeof operator.id !== 'number') {
    throw new ApiError('未登录或登录已失效，请重新登录', 403);
  }
  return operator;
}

@Injectable()
export class ProjectMembersService {
  constructor(private readonly prisma: PrismaService) {}

  /** service 只用 ProjectMembersDb 声明的方法，便于用 fake 注入做校验。 */
  private get db(): ProjectMembersDb {
    return this.prisma as unknown as ProjectMembersDb;
  }

  /** Django get_object_or_404(Project, id=...) → 404「资源不存在：请检查 ID 是否正确」。 */
  async getProjectOr404(projectId: number) {
    const project = await this.db.project.findUnique({
      where: { id: projectId }, include: { owner: true },
    });
    if (!project) throw notFound();
    return project;
  }

  /** membership + can_manage：与 Django 的两行判定逐字对齐。 */
  async permissions(project: any, operator: any): Promise<{ membership: any; canManage: boolean }> {
    const membership = await this.db.projectMember.findFirst({
      where: { projectId: project.id, userId: operator.id },
    });
    const canManage = project.ownerId === operator.id
      || !!operator.isSuperuser
      || (membership != null && (membership.role === 'owner' || membership.role === 'admin'));
    return { membership, canManage };
  }

  /** GET：成员可看，owner/超管/owner-admin 角色可管理。 */
  async list(projectId: number, operator: any) {
    const op = requireOperator(operator);
    const project = await this.getProjectOr404(projectId);
    const { membership, canManage } = await this.permissions(project, op);
    if (!(canManage || membership)) throw new ApiError('无权查看该项目成员', 403);
    const rows = await this.db.projectMember.findMany({
      where: { projectId: project.id },
      include: { user: true },
      orderBy: { id: 'asc' },
    });
    return {
      members: (rows || []).map((m: any) => ({
        user_id: m.userId,
        username: m.user?.username ?? '',
        role: m.role,
      })),
      can_manage: canManage,
      owner: project.owner?.username ?? '',
    };
  }

  /** POST：update_or_create 语义，201 新建 / 200 更新（与 Django update_or_create 一致）。 */
  async upsert(projectId: number, operator: any, body: any): Promise<{ status: number; data: any }> {
    const op = requireOperator(operator);
    const project = await this.getProjectOr404(projectId);
    const { canManage } = await this.permissions(project, op);
    if (!canManage) throw new ApiError('只有 Owner/管理员可以管理成员', 403);

    const data = body || {};
    const username = pyStr(data.username).trim();
    const role = pyStr(data.role) || 'tester';
    if (!(ROLE_CHOICES as readonly string[]).includes(role)) {
      throw new ApiError('role 不合法', 400);
    }
    const user = await this.db.user.findUnique({ where: { username } });
    if (!user) throw new ApiError(`用户不存在：${username}`, 404);

    const existing = await this.db.projectMember.findFirst({
      where: { projectId: project.id, userId: user.id },
    });
    const member = existing
      ? await this.db.projectMember.update({ where: { id: existing.id }, data: { role } })
      : await this.db.projectMember.create({ data: { projectId: project.id, userId: user.id, role } });
    const created = !existing;
    return {
      status: created ? 201 : 200,
      data: { user_id: user.id, username: user.username, role: member.role, created },
    };
  }

  /** DELETE：不能移除 owner；非成员 404；成功 {removed}。 */
  async remove(projectId: number, operator: any, body: any) {
    const op = requireOperator(operator);
    const project = await this.getProjectOr404(projectId);
    const { canManage } = await this.permissions(project, op);
    if (!canManage) throw new ApiError('只有 Owner/管理员可以管理成员', 403);

    const userId = pyInt((body || {}).user_id);
    if (userId === project.ownerId) throw new ApiError('不能移除项目 Owner', 400);
    const deleted = await this.db.projectMember.deleteMany({
      where: { projectId: project.id, userId },
    });
    if (!deleted || !deleted.count) throw new ApiError('该用户不是项目成员', 404);
    return { removed: userId };
  }
}
