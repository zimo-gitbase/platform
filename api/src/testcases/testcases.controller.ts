import { Body, Controller, Get, Param, Post, Req, Res } from '@nestjs/common';
import { Response } from 'express';
import { AuthService } from '../auth/auth.service';
import { TestcasesService, parseId } from './testcases.service';

/** 用例列表/创建：与 Django apps/testcases/views.py create_testcase_view 契约对等。 */
@Controller('projects/:projectId/testcases')
export class ProjectTestcasesController {
  constructor(
    private readonly service: TestcasesService,
    private readonly auth: AuthService,
  ) {}

  @Get()
  async list(@Param('projectId') projectId: string) {
    return this.service.listTestcases(parseId(projectId));
  }

  @Post()
  async create(
    @Param('projectId') projectId: string,
    @Req() req: any,
    @Body() body: any,
    @Res() res: Response,
  ) {
    const id = parseId(projectId);
    await this.service.getProjectOr404(id);
    const operator = req.user ?? (await this.auth.operator());
    const created = await this.service.createTestcase(id, body || {}, operator);
    return res.status(201).json(created);
  }
}

/** 用例详情（追溯视图）：与 Django testcase_detail（trace_for_testcase）契约对等。 */
@Controller('testcases')
export class TestcaseDetailController {
  constructor(private readonly service: TestcasesService) {}

  @Get(':caseId')
  async detail(@Param('caseId') caseId: string) {
    return this.service.testcaseTrace(parseId(caseId));
  }
}
