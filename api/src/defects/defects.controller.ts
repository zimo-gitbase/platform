import { Body, Controller, Get, Param, Post, Req } from '@nestjs/common';
import { AuthService } from '../auth/auth.service';
import { DefectsService } from './defects.service';

/** 项目缺陷列表：与 Django apps/defects/views.py list_project_defects 对等。 */
@Controller('projects/:projectId/defects')
export class ProjectDefectsController {
  constructor(private readonly defects: DefectsService) {}

  @Get()
  async list(@Param('projectId') projectId: string) {
    const project = await this.defects.findProjectOr404(Number(projectId));
    return this.defects.listProjectDefects(project.id);
  }
}

/** 缺陷详情/指派/状态流转/外部提交：与 Django apps/defects/views.py 对等。 */
@Controller('defects/:defectId')
export class DefectsController {
  constructor(
    private readonly defects: DefectsService,
    private readonly auth: AuthService,
  ) {}

  @Get()
  async detail(@Param('defectId') defectId: string) {
    return this.defects.detail(Number(defectId));
  }

  @Post('assign')
  async assign(@Req() req: any, @Param('defectId') defectId: string, @Body() body: any) {
    const operator = req.user ?? (await this.auth.operator());
    return this.defects.assign(Number(defectId), body || {}, operator);
  }

  @Post('status')
  async changeStatus(@Req() req: any, @Param('defectId') defectId: string, @Body() body: any) {
    const operator = req.user ?? (await this.auth.operator());
    return this.defects.changeStatus(Number(defectId), body || {}, operator);
  }

  @Post('submit-external')
  async submitExternal(@Param('defectId') defectId: string) {
    return this.defects.submitExternal(Number(defectId));
  }
}
