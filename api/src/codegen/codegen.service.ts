/**
 * 代码生成域服务：移植 Django apps/codegen/services.py + views.py。
 * 规则：生成/编辑/恢复都只新增 CodeVersion；恢复 = 把旧版内容复制为新版（source=restore）。
 * Django 的 ValueError（如静态门禁）经中间件转 500 {"error": "服务器内部错误：…"}，此处对齐。
 */
import { Injectable } from '@nestjs/common';
import { PrismaService } from '../prisma/prisma.service';
import { ApiError } from '../common/api-exception.filter';
import { notFound } from '../testcases/testcases.service';
import {
  generateApiTestCode, generateApiTsCode, generateAppTestCode,
  generateUiTestCode, generateUiTsCode,
} from './generators';
import { enforceGenerated } from './gate';
import { compileCheck } from './run-artifact';
import { caseSlug, pyInt } from './text-utils';

const DOES_NOT_EXIST = '服务器内部错误：CodeVersion matching query does not exist.';

@Injectable()
export class CodegenService {
  constructor(private readonly prisma: PrismaService) {}

  async getArtifactOr404(artifactId: number) {
    const artifact = await this.prisma.testCodeArtifact.findUnique({ where: { id: artifactId } });
    if (!artifact) throw notFound();
    return artifact;
  }

  /** 对应 _requirement_code_for：取用例第一条需求关联的编号（无则空串）。 */
  private async requirementCodeFor(testcaseId: number): Promise<string> {
    const link = await this.prisma.requirementCaseLink.findFirst({
      where: { testcaseId }, orderBy: { id: 'asc' }, include: { requirement: true },
    });
    return link ? link.requirement.code : '';
  }

  /** 门禁失败在 Django 是 ValueError -> 500「服务器内部错误：…」，此处统一包装。 */
  private async enforce(content: string, language: string): Promise<void> {
    try {
      await enforceGenerated(content, language);
    } catch (exc: any) {
      if (exc instanceof ApiError) throw exc;
      throw new ApiError(`服务器内部错误：${exc?.message ?? String(exc)}`, 500);
    }
  }

  /** 新增一个代码版本并推进 artifact.current_version（调用方负责事务）。 */
  private async addVersion(
    tx: any, artifact: any, testcaseCurrentVersion: number,
    data: {
      content: string; source: string; createdById?: number | null;
      changeNote?: string; restoredFrom?: number | null;
    },
  ) {
    const newNo = artifact.currentVersion + 1;
    const version = await tx.codeVersion.create({
      data: {
        artifactId: artifact.id, versionNo: newNo, content: data.content,
        basedOnTestcaseVersion: testcaseCurrentVersion, source: data.source,
        restoredFrom: data.restoredFrom ?? null, changeNote: data.changeNote ?? '',
        createdById: data.createdById ?? null,
      },
    });
    return { version, newNo };
  }

  /** 一键生成代码（对等 generate_for_testcase + generate_code_view）。 */
  async generate(caseId: number, data: any, operator: any) {
    const testcase = await this.prisma.testCase.findUnique({ where: { id: caseId } });
    if (!testcase) throw notFound();
    const method: string = data.method ?? 'GET';
    const pathArg: string = data.path ?? '/';
    const expectedStatus = pyInt(data.expected_status === undefined ? 200 : data.expected_status);
    const elements: Array<Record<string, any>> = data.elements ?? [];
    const pageName: string = data.page_name ?? 'Main';
    const language: string = data.language || 'py';
    const responseFields = data.response_fields || {};
    const expectValues = data.expect_values || {};

    const kind = ['api', 'ui', 'app'].includes(testcase.kind) ? testcase.kind : 'api';
    const requirementCode = await this.requirementCodeFor(testcase.id);
    const slug = caseSlug(testcase.code);

    if (kind === 'app') {
      const content = generateAppTestCode({
        caseCode: testcase.code, title: testcase.title, requirementCode,
      });
      await this.enforce(content, 'py');
      const filePath = `generated/app/test_${slug}.py`;
      const artifact = await this.prisma.$transaction(async (tx) => {
        const { artifact: art } = await this.findOrCreateArtifact(tx, testcase.id,
          { kind: 'app', filePath });
        const { newNo } = await this.addVersion(tx, art, testcase.currentVersion, {
          content, source: art.created ? 'ai_generated' : 'regenerated',
          createdById: operator.id,
        });
        return tx.testCodeArtifact.update({
          where: { id: art.id },
          data: { currentVersion: newNo, status: 'fresh', kind: 'app', filePath },
        });
      });
      return {
        artifact_id: artifact.id, version: artifact.currentVersion,
        file_path: artifact.filePath, language: artifact.language,
      };
    }

    let content: string;
    let filePath: string;
    let lang = 'py';
    if (kind === 'api' && language === 'ts') {
      content = generateApiTsCode({
        caseCode: testcase.code, title: testcase.title, method, path: pathArg,
        expectedStatus, requirementCode,
        responseFields: responseFields || {}, expectValues: expectValues || {},
      });
      filePath = `generated/api/test_${slug}.spec.ts`;
      lang = 'ts';
    } else if (kind === 'ui' && language === 'ts') {
      content = generateUiTsCode({
        caseCode: testcase.code, title: testcase.title,
        pageName, elements: elements || [], requirementCode,
      });
      filePath = `generated/ui/test_${slug}.spec.ts`;
      lang = 'ts';
    } else if (kind === 'ui') {
      content = generateUiTestCode({
        caseCode: testcase.code, title: testcase.title,
        pageName, elements: elements || [], requirementCode,
      });
      filePath = `generated/ui/test_${slug}.py`;
    } else {
      content = generateApiTestCode({
        caseCode: testcase.code, title: testcase.title, method,
        path: pathArg, expectedStatus, requirementCode,
      });
      filePath = `generated/api/test_${slug}.py`;
    }
    await this.enforce(content, lang);
    const artifact = await this.prisma.$transaction(async (tx) => {
      const { artifact: art } = await this.findOrCreateArtifact(tx, testcase.id,
        { kind, filePath, language: lang });
      const { newNo } = await this.addVersion(tx, art, testcase.currentVersion, {
        content, source: art.created ? 'ai_generated' : 'regenerated',
        createdById: operator.id,
      });
      return tx.testCodeArtifact.update({
        where: { id: art.id },
        data: { currentVersion: newNo, status: 'fresh', kind, language: lang, filePath },
      });
    });
    return {
      artifact_id: artifact.id, version: artifact.currentVersion,
      file_path: artifact.filePath, language: artifact.language,
    };
  }

  /** get_or_create(testcase=case)：多于一份时 Django 会 500，此处对齐。 */
  private async findOrCreateArtifact(
    tx: any, testcaseId: number,
    defaults: { kind: string; filePath: string; language?: string },
  ): Promise<{ artifact: any }> {
    const rows = await tx.testCodeArtifact.findMany({
      where: { testcaseId }, orderBy: { id: 'asc' },
    });
    if (rows.length > 1) {
      throw new ApiError(
        `服务器内部错误：get() returned more than one TestCodeArtifact -- it returned ${rows.length}!`, 500);
    }
    if (rows.length === 1) return { artifact: { ...rows[0], created: false } };
    const created = await tx.testCodeArtifact.create({
      data: {
        testcaseId, kind: defaults.kind, filePath: defaults.filePath,
        ...(defaults.language ? { language: defaults.language } : {}),
        currentVersion: 0,
      },
    });
    return { artifact: { ...created, created: true } };
  }

  /** 代码详情（对等 code_detail）。 */
  async detail(artifactId: number) {
    const artifact = await this.getArtifactOr404(artifactId);
    const current = await this.prisma.codeVersion.findUnique({
      where: { artifactId_versionNo: { artifactId: artifact.id, versionNo: artifact.currentVersion } },
    });
    if (!current) throw new ApiError(DOES_NOT_EXIST, 500);
    const versions = await this.prisma.codeVersion.findMany({
      where: { artifactId: artifact.id }, orderBy: { id: 'asc' },
    });
    return {
      id: artifact.id, testcase_id: artifact.testcaseId, kind: artifact.kind,
      language: artifact.language, file_path: artifact.filePath, status: artifact.status,
      current_version: artifact.currentVersion, content: current.content,
      versions: versions.map((v) => ({
        version_no: v.versionNo, source: v.source, restored_from: v.restoredFrom,
        change_note: v.changeNote, based_on_testcase_version: v.basedOnTestcaseVersion,
      })),
    };
  }

  /** 在线编辑保存为新版本（对等 save_code + save_code_view）。 */
  async save(artifactId: number, data: any, operator: any) {
    const artifact = await this.getArtifactOr404(artifactId);
    if (!data.content) throw new ApiError('content 必填');
    const version = await this.saveCode(artifact, String(data.content), operator, {
      changeNote: data.change_note ?? '',
    });
    return { version: version.versionNo };
  }

  /** save_code 本体：executions/其他域如需复用版本写入走这里。 */
  async saveCode(
    artifact: any, content: string, operator: any,
    opts: { changeNote?: string; source?: string; restoredFrom?: number | null } = {},
  ) {
    return this.prisma.$transaction(async (tx) => {
      const testcase = await tx.testCase.findUnique({ where: { id: artifact.testcaseId } });
      // artifact 与 testcase 是级联关系，testcase 必存在（同 Django artifact.testcase 直取）
      const { version, newNo } = await this.addVersion(tx, artifact, (testcase as any).currentVersion, {
        content, source: opts.source ?? 'manual_edit',
        restoredFrom: opts.restoredFrom ?? null, changeNote: opts.changeNote ?? '',
        createdById: operator.id,
      });
      await tx.testCodeArtifact.update({
        where: { id: artifact.id }, data: { currentVersion: newNo, status: 'fresh' },
      });
      return version;
    });
  }

  /** 恢复到指定历史版本（对等 restore_code + restore_code_view）。 */
  async restore(artifactId: number, data: any, operator: any) {
    const artifact = await this.getArtifactOr404(artifactId);
    if (!data.version_no) throw new ApiError('version_no 必填');
    const versionNo = pyInt(data.version_no);
    const target = await this.prisma.codeVersion.findUnique({
      where: { artifactId_versionNo: { artifactId: artifact.id, versionNo } },
    });
    if (!target) throw new ApiError(DOES_NOT_EXIST, 500);
    const version = await this.saveCode(artifact, target.content, operator, {
      source: 'restore', restoredFrom: versionNo, changeNote: `恢复自 v${versionNo}`,
    });
    return { version: version.versionNo, restored_from: version.restoredFrom };
  }

  /**
   * 在线调试（对等 debug_code_view，语法级）：Python 走子进程 compile 检查，
   * TS 给固定说明文案；结果记 DebugRun，不污染正式执行统计。
   */
  async debug(artifactId: number) {
    const artifact = await this.getArtifactOr404(artifactId);
    const current = await this.prisma.codeVersion.findUnique({
      where: { artifactId_versionNo: { artifactId: artifact.id, versionNo: artifact.currentVersion } },
    });
    if (!current) throw new ApiError(DOES_NOT_EXIST, 500);
    const run = await this.prisma.debugRun.create({
      data: { artifactId: artifact.id, codeVersion: artifact.currentVersion, status: 'running' },
    });
    if (artifact.language === 'ts') {
      const output = 'TypeScript 代码：平台内不做 Python 编译检查，语法由 TS 执行服务运行时校验（执行一次即可验证）';
      await this.prisma.debugRun.update({
        where: { id: run.id }, data: { stdout: output, exitCode: 0, status: 'passed' },
      });
      return { debug_run_id: run.id, status: 'passed', output };
    }
    const check = await compileCheck(current.content, artifact.filePath);
    const output = check.output;
    await this.prisma.debugRun.update({
      where: { id: run.id },
      data: { stdout: output, exitCode: check.ok ? 0 : 1, status: check.ok ? 'passed' : 'failed' },
    });
    return { debug_run_id: run.id, status: check.ok ? 'passed' : 'failed', output };
  }
}
