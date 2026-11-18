import {
  Body, Controller, Get, HttpCode, Param, Post, Req, Res, UploadedFile, UseInterceptors,
} from '@nestjs/common';
import { FileInterceptor } from '@nestjs/platform-express';
import { Response } from 'express';
import { PrismaService } from '../prisma/prisma.service';
import { AuthService } from '../auth/auth.service';
import { ApiError } from '../common/api-exception.filter';
import { RequirementsService } from './requirements.service';
import { CasegenService } from './casegen';
import { FileParseError, extractText } from './fileparse';

/** 需求域路由（与 Django apps/requirements_mgmt/views.py 契约对等）。 */
@Controller('projects/:projectId/requirements')
export class ProjectRequirementsController {
  constructor(
    private readonly prisma: PrismaService,
    private readonly auth: AuthService,
    private readonly requirements: RequirementsService,
  ) {}

  private async projectOr404(projectId: string) {
    const id = parseInt(projectId, 10);
    const project = Number.isFinite(id)
      ? await this.prisma.project.findUnique({ where: { id } })
      : null;
    if (!project) throw new ApiError('资源不存在：请检查 ID 是否正确', 404);
    return project;
  }

  @Post('import')
  @UseInterceptors(FileInterceptor('file'))
  async importDocument(
    @Param('projectId') projectId: string,
    @Req() req: any,
    @Body() body: any,
    @UploadedFile() file: any,
    @Res() res: Response,
  ) {
    const project = await this.projectOr404(projectId);
    const operator = req.user ?? (await this.auth.operator());
    if (!(await this.requirements.canWriteProject(operator, project))) {
      throw new ApiError('无项目写权限', 403);
    }
    let content: string | undefined;
    let title: string =
      body && body.title !== undefined ? body.title : '需求文档';
    if (file) {
      try {
        content = await extractText(file.originalname, file.buffer);
      } catch (exc) {
        if (exc instanceof FileParseError) {
          throw new ApiError(`文件解析失败：${exc.message}`);
        }
        throw exc;
      }
      title = body?.title || file.originalname;
    } else {
      content = body?.content;
    }
    if (!content) {
      throw new ApiError('content 必填：需求文档全文（或上传 .md/.txt/.docx/.pdf 文件）');
    }
    const created = await this.requirements.importDocument(
      project, title, content, operator,
    );
    return res.status(201).json({
      created: created.map((r) => ({ id: r.id, code: r.code, title: r.title })),
    });
  }

  @Get()
  async list(@Param('projectId') projectId: string) {
    const project = await this.projectOr404(projectId);
    const rows = await this.prisma.requirement.findMany({
      where: { projectId: project.id },
      orderBy: { code: 'asc' },
    });
    return {
      requirements: rows.map((r) => ({
        id: r.id,
        code: r.code,
        title: r.title,
        current_version: r.currentVersion,
        status: r.status,
      })),
    };
  }

  @Post()
  async create(
    @Param('projectId') projectId: string,
    @Req() req: any,
    @Body() body: any,
    @Res() res: Response,
  ) {
    const project = await this.projectOr404(projectId);
    const operator = req.user ?? (await this.auth.operator());
    const data = body || {};
    if (!data.title) throw new ApiError('title 必填');
    const created = await this.requirements.createRequirement(
      project.id,
      data.title,
      data.content !== undefined ? data.content : data.title,
      operator,
      data.acceptance_criteria ?? '',
    );
    return res.status(201).json({
      id: created.id, code: created.code, version: created.currentVersion,
    });
  }
}

@Controller('requirements')
export class RequirementActionsController {
  constructor(
    private readonly prisma: PrismaService,
    private readonly auth: AuthService,
    private readonly requirements: RequirementsService,
    private readonly casegen: CasegenService,
  ) {}

  private async requirementOr404(reqId: string) {
    const id = parseInt(reqId, 10);
    const reqRow = Number.isFinite(id)
      ? await this.prisma.requirement.findUnique({ where: { id } })
      : null;
    if (!reqRow) throw new ApiError('资源不存在：请检查 ID 是否正确', 404);
    return reqRow;
  }

  @Get(':reqId')
  async detail(@Param('reqId') reqId: string) {
    const reqRow = await this.requirementOr404(reqId);
    return this.requirements.traceForRequirement(reqRow);
  }

  @Post(':reqId/upgrade')
  @HttpCode(200)
  async upgrade(
    @Param('reqId') reqId: string,
    @Req() req: any,
    @Body() body: any,
  ) {
    const reqRow = await this.requirementOr404(reqId);
    const operator = req.user ?? (await this.auth.operator());
    const data = body || {};
    if (!data.content) throw new ApiError('content 必填：新版本需求内容');
    const updated = await this.requirements.upgradeRequirement(
      reqRow, data.content, operator, data.change_note ?? '',
    );
    return { id: updated.id, code: updated.code, version: updated.currentVersion };
  }

  @Post(':reqId/generate-cases')
  async generateCases(
    @Param('reqId') reqId: string,
    @Req() req: any,
    @Body() body: any,
    @Res() res: Response,
  ) {
    const reqRow = await this.requirementOr404(reqId);
    const created = await this.casegen.generateCasesForRequirement(
      reqRow,
      req.user ?? (await this.auth.operator()),
      body?.kinds ?? null,
    );
    return res.status(201).json({
      created: created.map((c) => ({ id: c.id, code: c.code, title: c.title })),
    });
  }
}
