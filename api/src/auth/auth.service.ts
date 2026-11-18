import { Injectable } from '@nestjs/common';
import { createHash, randomBytes } from 'crypto';
import { PrismaService } from '../prisma/prisma.service';
import { ApiError } from '../common/api-exception.filter';
import { hashPassword, passwordIsSet, verifyPassword } from '../common/password';

/** 正式登录（与 Django apps/core/auth_views.py 行为对等）：
 * setup 仅在未初始化时可用；登录签发 Bearer Token，服务端只存 SHA-256 哈希。 */
@Injectable()
export class AuthService {
  constructor(private readonly prisma: PrismaService) {}

  async setupDone(): Promise<boolean> {
    const users = await this.prisma.user.findMany({ select: { password: true } });
    return users.some((u) => passwordIsSet(u.password));
  }

  private async issueToken(userId: number, name = 'web'): Promise<string> {
    const raw = randomBytes(32).toString('base64url');
    await this.prisma.apiToken.create({
      data: { userId, keyHash: createHash('sha256').update(raw).digest('hex'), name },
    });
    return raw;
  }

  async resolveToken(authorization: string | undefined) {
    if (!authorization?.startsWith('Bearer ')) return null;
    const digest = createHash('sha256').update(authorization.slice(7).trim()).digest('hex');
    const token = await this.prisma.apiToken.findUnique({
      where: { keyHash: digest }, include: { user: true },
    });
    if (!token) return null;
    await this.prisma.apiToken.update({
      where: { id: token.id }, data: { lastUsedAt: new Date() },
    });
    return token.user;
  }

  /** 未登录时的操作者兜底（对齐 Django current_operator）：首个用户，没有就建 steven 占位。 */
  async operator() {
    const first = await this.prisma.user.findFirst({ orderBy: { id: 'asc' } });
    if (first) return first;
    return this.prisma.user.create({
      data: { username: 'steven', password: `!${randomBytes(16).toString('hex')}`, isStaff: true },
    });
  }

  async setup(body: any) {
    if (await this.setupDone()) throw new ApiError('系统已完成初始化，请直接登录', 403);
    const username = String(body?.username || 'steven').trim();
    const plain = String(body?.password ?? '');
    if (plain.length < 6) throw new ApiError('密码至少 6 位');
    const pwdHash = hashPassword(plain);
    const existing = await this.prisma.user.findUnique({ where: { username } });
    const user = existing && !passwordIsSet(existing.password)
      ? await this.prisma.user.update({
          where: { id: existing.id }, data: { password: pwdHash, isStaff: true },
        })
      : await this.prisma.user.create({
          data: { username, password: pwdHash, isStaff: true },
        });
    return { status: 201, data: { token: await this.issueToken(user.id), username: user.username } };
  }

  async login(body: any) {
    const user = await this.prisma.user.findUnique({
      where: { username: String(body?.username || '') },
    });
    if (!user || !user.isActive || !verifyPassword(String(body?.password ?? ''), user.password)) {
      throw new ApiError('用户名或密码不正确', 401);
    }
    return { token: await this.issueToken(user.id), username: user.username };
  }

  async logout(authorization: string | undefined) {
    if (authorization?.startsWith('Bearer ')) {
      const digest = createHash('sha256').update(authorization.slice(7).trim()).digest('hex');
      await this.prisma.apiToken.deleteMany({ where: { keyHash: digest } });
    }
    return { logged_out: true };
  }

  async me(user: any) {
    return {
      setup_needed: !(await this.setupDone()),
      auth_required: process.env.PLATFORM_AUTH_REQUIRED !== '0',
      username: user ? user.username : '',
      is_staff: !!user?.isStaff,
    };
  }

  async listUsers() {
    const rows = await this.prisma.user.findMany({ orderBy: { id: 'asc' } });
    return {
      users: rows.map((u) => ({
        id: u.id, username: u.username, is_staff: u.isStaff, is_active: u.isActive,
      })),
    };
  }

  async createUser(actor: any, body: any) {
    if (!actor?.isStaff) throw new ApiError('只有管理员（Owner）可以创建账号', 403);
    const username = String(body?.username || '').trim();
    const plain = String(body?.password ?? '');
    if (!username || plain.length < 6) throw new ApiError('用户名必填，密码至少 6 位');
    const exists = await this.prisma.user.findUnique({ where: { username } });
    if (exists) throw new ApiError('用户名已存在');
    const pwdHash = hashPassword(plain);
    const user = await this.prisma.user.create({
      data: { username, password: pwdHash, isStaff: !!body?.is_staff },
    });
    return { status: 201, data: { id: user.id, username: user.username } };
  }
}
