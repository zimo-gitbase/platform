/**
 * 项目扩展域服务：移植 Django apps/projects/views.py 的扩展视图逻辑
 * （接口发现 / Postman 导入 / 发现生成用例 / 基础安全扫描 / 环境自检与补齐）。
 * 契约、Fuzz、环境配方分别在 contract.ts / fuzz.ts / envrecipes.ts。
 */
import { createHash } from 'crypto';
import { Injectable } from '@nestjs/common';
import { PrismaService } from '../prisma/prisma.service';
import { ApiError } from '../common/api-exception.filter';
import { notFound } from '../testcases/testcases.service';
import { TestcasesService } from '../testcases/testcases.service';
import { CodegenService } from '../codegen/codegen.service';
import { LlmService } from '../common/llm';
import { provision, provisionStatus } from '../executions/provision';
import { ContractService } from './contract';
import {
  apiFingerprint, parseOpenapi, parsePostmanCollection, parseSourceCode, type ParsedApi,
} from './discovery';
import { scanSecurityHeaders } from './security-scan';
import { valueError, whichSync } from './util';

@Injectable()
export class ProjectsExtService {
  constructor(
    private readonly prisma: PrismaService,
    private readonly testcases: TestcasesService,
    private readonly codegen: CodegenService,
    private readonly contract: ContractService,
    private readonly llm: LlmService,
  ) {}

  async getProjectOr404(projectId: number) {
    const project = await this.prisma.project.findUnique({ where: { id: projectId } });
    if (!project) throw notFound();
    return project;
  }

  // ---------- 接口发现 ----------

  /** discover()：OpenAPI/源码解析后按指纹 update_or_create，返回保存行（发现顺序）。 */
  private async discoverSave(
    projectId: number, openapiText: string, sourceCode: string,
  ): Promise<any[]> {
    const found: ParsedApi[] = [];
    if ((openapiText || '').trim()) {
      let doc: any;
      let parsed = true;
      try {
        doc = JSON.parse(openapiText);
      } catch {
        parsed = false; // 对齐 Django：JSON 非法时静默跳过 OpenAPI 部分
      }
      if (parsed) {
        try {
          found.push(...parseOpenapi(doc));
        } catch (exc: any) {
          throw valueError(exc?.message ?? String(exc));
        }
      }
    }
    if ((sourceCode || '').trim()) {
      found.push(...parseSourceCode(sourceCode));
    }
    const saved: any[] = [];
    for (const api of found) {
      const fp = apiFingerprint(api.method, api.path);
      const row = await this.prisma.discoveredApi.upsert({
        where: { projectId_fingerprint: { projectId, fingerprint: fp } },
        create: {
          projectId, fingerprint: fp, method: api.method, path: api.path,
          summary: api.summary || '', source: api.source || 'openapi',
          responseFields: (api.response_fields || {}) as any,
        },
        update: {
          method: api.method, path: api.path,
          summary: api.summary || '', source: api.source || 'openapi',
          responseFields: (api.response_fields || {}) as any,
        },
      });
      saved.push(row);
    }
    return saved;
  }

  /** GET 列表：order_by("path")。 */
  async discoverList(projectId: number) {
    await this.getProjectOr404(projectId);
    const rows = await this.prisma.discoveredApi.findMany({
      where: { projectId }, orderBy: [{ path: 'asc' }, { id: 'asc' }],
    });
    return {
      apis: rows.map((a) => ({
        id: a.id, method: a.method, path: a.path, summary: a.summary, source: a.source,
      })),
    };
  }

  /** POST 发现：保存接口；带 OpenAPI 时同步记契约快照（内容变了才存版）。 */
  async discoverPost(projectId: number, body: any, operator: any) {
    const project = await this.getProjectOr404(projectId);
    const data = body || {};
    const saved = await this.discoverSave(
      project.id, data.openapi || '', data.source_code || '',
    );
    const payload: any = {
      discovered: saved.length,
      apis: saved.map((a) => ({ id: a.id, method: a.method, path: a.path })),
    };
    if (String(data.openapi || '').trim()) {
      const info = await this.contract.recordSnapshot(project, data.openapi, operator);
      if (info !== null) payload.contract = info;
    }
    return payload;
  }

  /** Postman 集合导入 -> 接口清单（指纹不含来源，与手工计算口径一致）。 */
  async importPostman(projectId: number, body: any) {
    await this.getProjectOr404(projectId);
    let collection = (body || {}).collection;
    if (typeof collection === 'string') {
      try {
        collection = JSON.parse(collection);
      } catch {
        throw new ApiError('collection 不是合法 JSON');
      }
    }
    if (!collection || typeof collection !== 'object' || Array.isArray(collection)) {
      throw new ApiError('collection 必填：Postman 集合 JSON');
    }
    const saved: any[] = [];
    for (const row of parsePostmanCollection(collection)) {
      const fp = createHash('sha256')
        .update(`${row.method} ${row.path}`, 'utf-8').digest('hex').slice(0, 32);
      const api = await this.prisma.discoveredApi.upsert({
        where: { projectId_fingerprint: { projectId, fingerprint: fp } },
        create: {
          projectId, fingerprint: fp, method: row.method, path: row.path,
          summary: String(row.summary || '').slice(0, 300), source: 'postman',
          responseFields: {},
        },
        update: {
          method: row.method, path: row.path,
          summary: String(row.summary || '').slice(0, 300), source: 'postman',
        },
      });
      saved.push(api);
    }
    return {
      discovered: saved.length,
      apis: saved.map((a) => ({ id: a.id, method: a.method, path: a.path })),
    };
  }

  /** 发现接口 -> 一键生成接口用例，并可同时生成代码。 */
  async generateCasesFromApis(projectId: number, body: any, operator: any) {
    await this.getProjectOr404(projectId);
    const data = body || {};
    let apiIds: number[] = Array.isArray(data.api_ids) && data.api_ids.length
      ? data.api_ids.map((v: any) => Number(v))
      : (await this.prisma.discoveredApi.findMany({
        where: { projectId }, select: { id: true }, orderBy: { id: 'asc' },
      })).map((a) => a.id);
    apiIds = apiIds.filter((v) => Number.isInteger(v));
    const apis = await this.prisma.discoveredApi.findMany({
      where: { projectId, id: { in: apiIds } }, orderBy: { id: 'asc' },
    });
    const created: Array<{ case_id: number; code: string; artifact_id: number | null }> = [];
    for (const api of apis) {
      const title = api.summary || `${api.method} ${api.path} 接口验证`;
      const createdCase = await this.testcases.createTestcase(projectId, {
        title, kind: 'api',
        steps: [{ step: `${api.method} ${api.path}`, expect: '状态码 200' }],
      }, operator);
      let artifactId: number | null = null;
      const autoCode = data.auto_code === undefined ? true : !!data.auto_code;
      if (autoCode) {
        const artifact = await this.codegen.generate(createdCase.id, {
          method: api.method, path: api.path,
          language: data.language || 'py',
          response_fields: api.responseFields || {},
        }, operator);
        artifactId = artifact.artifact_id;
      }
      created.push({ case_id: createdCase.id, code: createdCase.code, artifact_id: artifactId });
    }
    return { created };
  }

  // ---------- 基础安全扫描 ----------

  async securityScan(projectId: number, body: any) {
    const project = await this.getProjectOr404(projectId);
    const baseUrl = (body || {}).base_url || '';
    if (!baseUrl) throw new ApiError('base_url 必填');
    const result = await scanSecurityHeaders(project, String(baseUrl));
    if (!result.allowed) throw new ApiError(result.error, 403);
    return result;
  }

  // ---------- 环境自检 / 自动补齐 ----------

  /** 环境自检：与 Django environment_check 的检查项、顺序、note 逐项对齐。 */
  async environmentCheck(projectId: number, body: any) {
    await this.getProjectOr404(projectId);
    const data = body || {};
    const checks: Array<Record<string, any>> = [];
    let dbOk = true;
    try {
      await this.prisma.$queryRaw`SELECT 1`;
    } catch {
      dbOk = false;
    }
    checks.push({ name: '平台数据库', ok: dbOk });
    const ps = await provisionStatus();
    checks.push({ name: 'pytest 执行器', ok: ps.pytest });
    checks.push({
      name: 'playwright（UI 执行）', ok: ps.playwright,
      note: '未安装时 UI 用例会记为环境跳过，不误报 BUG',
    });
    const llmSt = await this.llm.status();
    checks.push({
      name: '大模型（magpie）', ok: llmSt.configured ? llmSt.ok : true,
      note: llmSt.configured ? llmSt.model || llmSt.note : '未配置，语义功能走规则版',
    });
    checks.push({
      name: 'UI 执行环境（Playwright+Chromium）', ok: ps.playwright && ps.chromium,
      note: '缺失时点下方「自动补齐环境」安装',
    });
    const docker = whichSync('docker');
    checks.push({
      name: 'Docker', ok: !!docker,
      note: docker ? '已安装，可用 start-prod.sh 起 MySQL 生产形态' : '未安装，生产形态不可用（开发模式不受影响）',
    });
    const dbUrl = process.env.DATABASE_URL || '';
    checks.push({
      name: '数据库模式', ok: true,
      note: dbUrl.includes('mysql') ? 'MySQL 生产模式'
        : dbUrl.includes('postgres') ? 'PostgreSQL 生产模式' : 'SQLite 开发模式',
    });
    let appiumOk = false;
    try {
      const resp = await fetch('http://127.0.0.1:4723/status', {
        signal: AbortSignal.timeout(3000),
      });
      appiumOk = resp.status === 200;
    } catch {
      appiumOk = false;
    }
    checks.push({
      name: 'Appium 服务', ok: appiumOk,
      note: appiumOk ? '已启动，App 用例可真机执行' : '未启动（127.0.0.1:4723），App 用例会记为环境跳过',
    });
    const baseUrl = data.base_url || '';
    if (baseUrl) {
      try {
        const resp = await fetch(String(baseUrl), { signal: AbortSignal.timeout(8000) });
        checks.push({
          name: `被测地址 ${baseUrl}`, ok: resp.status < 500, note: `HTTP ${resp.status}`,
        });
      } catch (exc: any) {
        checks.push({
          name: `被测地址 ${baseUrl}`, ok: false,
          note: String(exc?.message ?? exc).slice(0, 200),
        });
      }
    }
    return { project_id: projectId, checks, all_ok: checks.every((c) => c.ok) };
  }

  /** 环境自动补齐：复用 executions 域 provision 实现（同一口径）。 */
  async environmentProvision(projectId: number, body: any) {
    await this.getProjectOr404(projectId);
    return provision(!!(body || {}).dry_run);
  }
}
