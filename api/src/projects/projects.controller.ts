import { Body, Controller, Get, Post, Req, Res } from '@nestjs/common';
import { Response } from 'express';
import { PrismaService } from '../prisma/prisma.service';
import { AuthService } from '../auth/auth.service';
import { ApiError } from '../common/api-exception.filter';

/** 项目列表/创建：与 Django apps/projects/views.py projects() 契约对等。
 * 创建时自动给操作者挂 owner 成员（ProjectMember），与 Django 一致。 */
@Controller('projects')
export class ProjectsController {
  constructor(private readonly prisma: PrismaService, private readonly auth: AuthService) {}

  @Get()
  async list() {
    const rows = await this.prisma.project.findMany({ orderBy: { id: 'asc' } });
    return { projects: rows.map((p) => ({ id: p.id, name: p.name, key: p.key })) };
  }

  @Post()
  async create(@Req() req: any, @Body() body: any, @Res() res: Response) {
    const data = body || {};
    if (!data.name || !data.key) throw new ApiError('name 与 key 必填');
    const operator = req.user ?? (await this.auth.operator());
    const project = await this.prisma.project.create({
      data: {
        name: String(data.name), key: String(data.key),
        description: String(data.description || ''),
        ownerId: operator.id,
        allowedHosts: Array.isArray(data.allowed_hosts) ? data.allowed_hosts : [],
      },
    });
    await this.prisma.projectMember.create({
      data: { projectId: project.id, userId: operator.id, role: 'owner' },
    });
    return res.status(201).json({ id: project.id, name: project.name, key: project.key });
  }
}
