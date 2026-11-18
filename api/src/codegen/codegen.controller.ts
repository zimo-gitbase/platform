import { Body, Controller, Get, HttpCode, Param, Post, Req } from '@nestjs/common';
import { AuthService } from '../auth/auth.service';
import { parseId } from '../testcases/testcases.service';
import { CodegenService } from './codegen.service';

/** 一键生成代码：POST /api/testcases/:caseId/generate-code（Django 返回 201）。 */
@Controller('testcases/:caseId')
export class TestcaseCodeController {
  constructor(
    private readonly codegen: CodegenService,
    private readonly auth: AuthService,
  ) {}

  @Post('generate-code')
  async generate(@Req() req: any, @Param('caseId') caseId: string, @Body() body: any) {
    const operator = req.user ?? (await this.auth.operator());
    return this.codegen.generate(parseId(caseId), body || {}, operator);
  }
}

/** 代码详情/保存/恢复/调试：/api/code/:artifactId/...（Django ok() 均为 200）。 */
@Controller('code/:artifactId')
export class CodeController {
  constructor(
    private readonly codegen: CodegenService,
    private readonly auth: AuthService,
  ) {}

  @Get()
  async detail(@Param('artifactId') artifactId: string) {
    return this.codegen.detail(parseId(artifactId));
  }

  @Post('save')
  @HttpCode(200)
  async save(@Req() req: any, @Param('artifactId') artifactId: string, @Body() body: any) {
    const operator = req.user ?? (await this.auth.operator());
    return this.codegen.save(parseId(artifactId), body || {}, operator);
  }

  @Post('restore')
  @HttpCode(200)
  async restore(@Req() req: any, @Param('artifactId') artifactId: string, @Body() body: any) {
    const operator = req.user ?? (await this.auth.operator());
    return this.codegen.restore(parseId(artifactId), body || {}, operator);
  }

  @Post('debug')
  @HttpCode(200)
  async debug(@Param('artifactId') artifactId: string) {
    return this.codegen.debug(parseId(artifactId));
  }
}
