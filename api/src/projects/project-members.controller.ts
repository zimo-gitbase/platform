/**
 * 项目成员控制器：/api/projects/:projectId/members 的 GET/POST/DELETE 原生实现。
 * 对应 Django apps/projects/views.py::project_members_view（原 parity 代理已删除）。
 *
 * 认证：沿用其它原生 controller 的 `req.user ?? auth.operator()`；
 * AuthGuard 已对无效 Token 返回 401，服务层对「拿不到操作者」与无权限再抛 403（ApiError）。
 */
import {
  Body, Controller, Delete, Get, Param, Post, Req, Res,
} from '@nestjs/common';
import { Response } from 'express';
import { AuthService } from '../auth/auth.service';
import { parseId } from '../testcases/testcases.service';
import { ProjectMembersService } from './project-members.service';

@Controller('projects/:projectId/members')
export class ProjectMembersController {
  constructor(
    private readonly service: ProjectMembersService,
    private readonly auth: AuthService,
  ) {}

  private async operator(req: any) {
    return req?.user ?? (await this.auth.operator());
  }

  @Get()
  async list(@Param('projectId') projectId: string, @Req() req: any) {
    return this.service.list(parseId(projectId), await this.operator(req));
  }

  @Post()
  async upsert(
    @Param('projectId') projectId: string,
    @Req() req: any, @Body() body: any, @Res() res: Response,
  ) {
    const result = await this.service.upsert(parseId(projectId), await this.operator(req), body || {});
    return res.status(result.status).json(result.data);
  }

  @Delete()
  async remove(
    @Param('projectId') projectId: string,
    @Req() req: any, @Body() body: any,
  ) {
    return this.service.remove(parseId(projectId), await this.operator(req), body || {});
  }
}
