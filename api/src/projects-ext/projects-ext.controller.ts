/**
 * 项目扩展域控制器：与 Django apps/projects/views.py 的扩展路由契约对等。
 * - discover / postman / generate-cases / env-recipes 创建 / api-fuzz 创建返回 201；
 * - security/scan、environments/*、api-contract 在 Django 是无方法限制的函数视图，用 @All 对齐；
 * - ValueError 类校验经 service 以 500「服务器内部错误：…」口径抛出（ApiErrorMiddleware 对等）。
 */
import {
  All, Body, Controller, Get, Param, Post, Req, Res,
} from '@nestjs/common';
import { Response } from 'express';
import { PrismaService } from '../prisma/prisma.service';
import { AuthService } from '../auth/auth.service';
import { parseId } from '../testcases/testcases.service';
import { ProjectsExtService } from './projects-ext.service';
import { ContractService } from './contract';
import { EnvRecipesService, serializeRecipe } from './envrecipes';
import { FuzzService, serializeFuzzRun } from './fuzz';
import { valueError } from './util';

@Controller('projects/:projectId')
export class ProjectsExtController {
  constructor(
    private readonly service: ProjectsExtService,
    private readonly contract: ContractService,
    private readonly recipes: EnvRecipesService,
    private readonly fuzz: FuzzService,
    private readonly prisma: PrismaService,
    private readonly auth: AuthService,
  ) {}

  @Get('discover')
  async discoverList(@Param('projectId') projectId: string) {
    return this.service.discoverList(parseId(projectId));
  }

  @Post('discover')
  async discoverPost(
    @Param('projectId') projectId: string,
    @Req() req: any, @Body() body: any, @Res() res: Response,
  ) {
    const id = parseId(projectId);
    await this.service.getProjectOr404(id);
    const operator = req.user ?? (await this.auth.operator());
    const payload = await this.service.discoverPost(id, body || {}, operator);
    return res.status(201).json(payload);
  }

  @All('api-contract')
  async apiContract(@Param('projectId') projectId: string) {
    const project = await this.service.getProjectOr404(parseId(projectId));
    return this.contract.contractOverview(project);
  }

  @Get('api-fuzz')
  async fuzzList(@Param('projectId') projectId: string) {
    const id = parseId(projectId);
    await this.service.getProjectOr404(id);
    const runs = await this.prisma.apiFuzzRun.findMany({
      where: { projectId: id }, orderBy: [{ createdAt: 'desc' }, { id: 'desc' }], take: 20,
    });
    return { runs: runs.map(serializeFuzzRun) };
  }

  @Post('api-fuzz')
  async fuzzCreate(
    @Param('projectId') projectId: string,
    @Req() req: any, @Body() body: any, @Res() res: Response,
  ) {
    const id = parseId(projectId);
    const project = await this.service.getProjectOr404(id);
    const data = body || {};
    const baseUrl = String(data.base_url || '').trim();
    if (!baseUrl) throw valueError('需要 base_url（被测服务地址）');
    const operator = req.user ?? (await this.auth.operator());
    const run = await this.fuzz.runFuzz(project, {
      baseUrl, maxExamples: data.max_examples, user: operator,
    });
    return res.status(201).json(serializeFuzzRun(run));
  }

  @Get('env-recipes')
  async recipesList(@Param('projectId') projectId: string) {
    const id = parseId(projectId);
    await this.service.getProjectOr404(id);
    const rows = await this.recipes.listRecipes(id);
    return { recipes: rows.map(serializeRecipe) };
  }

  @Post('env-recipes')
  async recipesCreate(
    @Param('projectId') projectId: string,
    @Req() req: any, @Body() body: any, @Res() res: Response,
  ) {
    const id = parseId(projectId);
    await this.service.getProjectOr404(id);
    const operator = req.user ?? (await this.auth.operator());
    const recipe = await this.recipes.createRecipe(id, body || {}, operator);
    return res.status(201).json(serializeRecipe(recipe));
  }

  @Post('discover/generate-cases')
  async generateCases(
    @Param('projectId') projectId: string,
    @Req() req: any, @Body() body: any, @Res() res: Response,
  ) {
    const id = parseId(projectId);
    await this.service.getProjectOr404(id);
    const operator = req.user ?? (await this.auth.operator());
    const payload = await this.service.generateCasesFromApis(id, body || {}, operator);
    return res.status(201).json(payload);
  }

  @Post('discover/postman')
  async importPostman(
    @Param('projectId') projectId: string,
    @Body() body: any, @Res() res: Response,
  ) {
    const payload = await this.service.importPostman(parseId(projectId), body || {});
    return res.status(201).json(payload);
  }

  @All('security/scan')
  async securityScan(@Param('projectId') projectId: string, @Body() body: any) {
    return this.service.securityScan(parseId(projectId), body || {});
  }

  @All('environments/check')
  async environmentCheck(@Param('projectId') projectId: string, @Body() body: any) {
    return this.service.environmentCheck(parseId(projectId), body || {});
  }

  @All('environments/provision')
  async environmentProvision(@Param('projectId') projectId: string, @Body() body: any) {
    return this.service.environmentProvision(parseId(projectId), body || {});
  }
}

/** 环境配方动作：POST /api/env-recipes/:recipeId/<up|down>。 */
@Controller('env-recipes')
export class EnvRecipeActionController {
  constructor(private readonly recipes: EnvRecipesService) {}

  @All(':recipeId/:action')
  async action(
    @Param('recipeId') recipeId: string,
    @Param('action') action: string,
    @Body() body: any,
  ) {
    const recipe = await this.recipes.getRecipeOr404(parseId(recipeId));
    if (action !== 'up' && action !== 'down') {
      throw valueError('action 只能是 up / down');
    }
    let updated: any;
    if (action === 'up') {
      updated = await this.recipes.recipeUp(recipe);
    } else {
      updated = await this.recipes.recipeDown(recipe, !!((body || {}).remove_volumes));
    }
    return serializeRecipe(updated);
  }
}
