/**
 * 接口属性化 Fuzz：移植 Django apps/projects/fuzz.py（Schemathesis 子进程接入）。
 * 用项目最近一份契约快照对真实服务自动生成边界/异常输入，校验状态码与响应模式。
 * 安全边界与其它引擎一致：目标必须命中项目白名单或本机/内网；每接口样例数有硬上限。
 * 判定：JUnit 报告里带 failure/error 的用例即失败项；只有消息显示 5xx 的崩溃类才
 * 自动建缺陷（标题去重），模式不符类只进报告等分诊——与安全域同一噪音治理口径。
 */
import { existsSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'fs';
import { tmpdir } from 'os';
import { join } from 'path';
import { Injectable } from '@nestjs/common';
import { PrismaService } from '../prisma/prisma.service';
import { hostAllowed } from './security-scan';
import { isoOrNull, runProcess, valueError, whichSync } from './util';

export const FIVE_XX = /\b5\d\d\b|Internal Server Error|服务器内部错误|ST101/;

/** SCHEMATHESIS_BIN 设置后为权威（不存在则返回 null，不再回退 PATH），与 Django 一致。 */
export function findSchemathesis(): string | null {
  if ('SCHEMATHESIS_BIN' in process.env) {
    const p = process.env.SCHEMATHESIS_BIN || '';
    return p && existsSync(p) ? p : null;
  }
  return whichSync('schemathesis');
}

/** 返回 [文件名, 文本]：优先快照原文；否则按端点清单重构宽松 spec。 */
export function specDocument(snapshot: { rawSpec: string; endpoints: any }): [string, string] {
  if (snapshot.rawSpec) {
    try {
      JSON.parse(snapshot.rawSpec);
      return ['openapi.json', snapshot.rawSpec];
    } catch {
      return ['openapi.yaml', snapshot.rawSpec];
    }
  }
  const typeMap: Record<string, string> = {
    string: 'string', integer: 'integer', number: 'number',
    boolean: 'boolean', array: 'array', object: 'object',
  };
  const paths: Record<string, any> = {};
  for (const ep of snapshot.endpoints || []) {
    const props: Record<string, any> = {};
    for (const [name, t] of Object.entries<any>(ep.response_fields || {})) {
      props[name] = { type: typeMap[String(t)] || 'string' };
    }
    if (!paths[ep.path]) paths[ep.path] = {};
    paths[ep.path][String(ep.method).toLowerCase()] = {
      responses: {
        '200': {
          description: 'ok',
          content: { 'application/json': { schema: { type: 'object', properties: props } } },
        },
      },
    };
  }
  const doc = { openapi: '3.0.0', info: { title: 'reconstructed', version: '1.0' }, paths };
  return ['openapi.json', JSON.stringify(doc)];
}

function decodeEntities(s: string): string {
  return s
    .replace(/&lt;/g, '<')
    .replace(/&gt;/g, '>')
    .replace(/&quot;/g, '"')
    .replace(/&apos;/g, "'")
    .replace(/&#(\d+);/g, (_, n) => String.fromCodePoint(Number(n)))
    .replace(/&#x([0-9a-fA-F]+);/g, (_, n) => String.fromCodePoint(parseInt(n, 16)))
    .replace(/&amp;/g, '&');
}

function attrValue(attrs: string, name: string): string {
  const m = attrs.match(new RegExp(`\\b${name}\\s*=\\s*"([^"]*)"`))
    || attrs.match(new RegExp(`\\b${name}\\s*=\\s*'([^']*)'`));
  return m ? decodeEntities(m[1]) : '';
}

/** 元素正文文本：优先 CDATA 原文，否则去标签后解实体（对齐 ElementTree 的 .text 常用形态）。 */
function elementText(inner: string): string {
  const cdata = [...inner.matchAll(/<!\[CDATA\[([\s\S]*?)\]\]>/g)].map((x) => x[1]);
  if (cdata.length) return cdata.join('');
  return decodeEntities(inner.replace(/<[^>]+>/g, ''));
}

export interface FuzzFailure { endpoint: string; check: string; message: string }

/**
 * Schemathesis 4 的 JUnit 形态解析（对齐 fuzz._parse_junit）：
 * 每个生成的用例一个 testcase（name=「GET /path」），失败细节在 failure 元素正文里
 * （- ST101 Server error 这类条目 + 复现 curl），message 属性只是 ST 代码列表。
 */
export function parseJUnit(xml: string): { total: number; failures: FuzzFailure[] } {
  let total = 0;
  const failures: FuzzFailure[] = [];
  const caseRe = /<testcase\b([^>]*?)(?:\/>|>([\s\S]*?)<\/testcase>)/g;
  let m: RegExpExecArray | null;
  while ((m = caseRe.exec(xml)) !== null) {
    total += 1;
    const endpoint = attrValue(m[1], 'name') || attrValue(m[1], 'classname') || '';
    const inner = m[2] || '';
    const failRe = /<(failure|error)\b([^>]*?)(?:\/>|>([\s\S]*?)<\/\1>)/g;
    let f: RegExpExecArray | null;
    while ((f = failRe.exec(inner)) !== null) {
      const codes = attrValue(f[2], 'message').trim();
      const text = elementText(f[3] || '').trim();
      const titles = [...text.matchAll(/^- (ST\d+ [^\n]+)/gm)].map((x) => x[1]);
      const check = titles.length ? titles.join('; ') : codes;
      failures.push({
        endpoint, check: check.slice(0, 200),
        message: (text || codes).slice(0, 400),
      });
    }
  }
  return { total, failures };
}

export function serializeFuzzRun(run: any): Record<string, any> {
  return {
    id: run.id, spec_version: run.specVersion, base_url: run.baseUrl,
    max_examples: run.maxExamples, status: run.status, failures: run.failures,
    summary: run.summary, note: run.note, defect_codes: run.defectCodes,
    created_at: isoOrNull(run.createdAt),
  };
}

@Injectable()
export class FuzzService {
  constructor(private readonly prisma: PrismaService) {}

  /** 缺陷编号：BUG-NNN 按项目内计数+1 起顺延避重（对齐 defects.services._next_code）。 */
  private async nextDefectCode(projectId: number): Promise<string> {
    let n = (await this.prisma.defect.count({ where: { projectId } })) + 1;
    const fmt = (v: number) => `BUG-${String(v).padStart(3, '0')}`;
    while (await this.prisma.defect.findFirst({ where: { projectId, code: fmt(n) } })) n++;
    return fmt(n);
  }

  /** 5xx 崩溃类失败自动建缺陷（标题去重、免审批），对齐 fuzz._create_fuzz_defect。 */
  async createFuzzDefect(
    projectId: number, failure: FuzzFailure, user: any,
  ): Promise<{ defect: any; created: boolean }> {
    const title = `[接口Fuzz] ${failure.endpoint} · ${failure.check}`.slice(0, 300);
    const existing = await this.prisma.defect.findFirst({
      where: { projectId, title, status: { notIn: ['closed', 'verified'] } },
      orderBy: { id: 'asc' },
    });
    if (existing) return { defect: existing, created: false };
    const defect = await this.prisma.defect.create({
      data: {
        projectId, code: await this.nextDefectCode(projectId), title,
        severity: 'major', reporterId: user?.id ?? null, currentVersion: 1,
      },
    });
    await this.prisma.defectVersion.create({
      data: {
        defectId: defect.id, versionNo: 1, statusSnapshot: 'new',
        createdById: user?.id ?? null,
        description:
          `Schemathesis 属性化 Fuzz 检出服务端 5xx 崩溃。\n接口：${failure.endpoint}\n`
          + `检查：${failure.check}\n信息：${failure.message}\n`
          + '说明：只有 5xx 崩溃类自动建单；模式不符类失败请在 Fuzz 报告中分诊。',
        reproduceSteps: ['在接口发现页运行接口 Fuzz', '按接口与检查项定位失败', '修复后复跑确认'],
      },
    });
    return { defect, created: true };
  }

  /** 运行一次 Fuzz：建行 -> 各早退分支逐项落库（与 Django run_fuzz 的 save 点对齐）。 */
  async runFuzz(project: { id: number; allowedHosts?: any }, args: {
    baseUrl: string; maxExamples?: any; user?: any;
  }): Promise<any> {
    let maxExamples = args.maxExamples;
    if (!maxExamples) {
      maxExamples = 30;
    } else {
      const n = Number(maxExamples);
      if (Number.isNaN(n)) {
        throw valueError(`invalid literal for int() with base 10: '${String(maxExamples)}'`);
      }
      maxExamples = Math.trunc(n);
    }
    maxExamples = Math.max(1, Math.min(200, maxExamples));
    const user = args.user ?? null;
    let run = await this.prisma.apiFuzzRun.create({
      data: {
        projectId: project.id, baseUrl: args.baseUrl,
        maxExamples, status: 'running', createdById: user?.id ?? null,
        failures: [], summary: {}, defectCodes: [],
      },
    });
    const save = async (data: Record<string, any>) => {
      run = await this.prisma.apiFuzzRun.update({ where: { id: run.id }, data });
      return run;
    };
    const snapshot = await this.prisma.apiSpecSnapshot.findFirst({
      where: { projectId: project.id }, orderBy: { versionNo: 'desc' },
    });
    if (!snapshot) {
      await save({
        status: 'error',
        note: '尚无契约快照：先在接口发现页导入一次 OpenAPI（发现即生成快照），再运行 Fuzz',
      });
      return run;
    }
    run = await save({ specVersion: snapshot.versionNo });
    if (!hostAllowed(project, args.baseUrl)) {
      await save({
        status: 'skipped',
        note: '目标不在授权白名单内：Fuzz 只允许项目 allowed_hosts 中的域名或本机/内网测试地址',
      });
      return run;
    }
    const binary = findSchemathesis();
    if (!binary) {
      await save({
        status: 'skipped',
        note: '未找到 Schemathesis：在后端环境 pip install schemathesis，或设置 SCHEMATHESIS_BIN 指向可执行文件',
      });
      return run;
    }
    const [filename, text] = specDocument(snapshot);
    const tmp = mkdtempSync(join(tmpdir(), 'platform-fuzz-'));
    try {
      const specPath = join(tmp, filename);
      writeFileSync(specPath, text, 'utf-8');
      const junitPath = join(tmp, 'junit.xml');
      const cmd = [binary, 'run', specPath, '-u', args.baseUrl,
        '-n', String(maxExamples), '--request-timeout', '10',
        '--report', 'junit', '--report-junit-path', junitPath];
      const proc = await runProcess(cmd, { timeoutSec: 900 });
      if (proc.timedOut) {
        await save({
          status: 'error',
          note: 'Schemathesis 执行超时（900s）：接口过多或样例过大，请调小样例数后重试',
        });
        return run;
      }
      if (!existsSync(junitPath)) {
        await save({
          status: 'error',
          note: `Schemathesis 未产出报告（退出码 ${proc.code}）：`
            + (proc.stderr || proc.stdout || '').slice(-600),
        });
        return run;
      }
      const { total, failures } = parseJUnit(readFileSync(junitPath, 'utf-8'));
      const defectCodes: string[] = [...((run.defectCodes as any[]) || [])];
      const crashes = failures.filter((f) => FIVE_XX.test(`${f.check} ${f.message}`));
      for (const f of crashes) {
        const { defect, created } = await this.createFuzzDefect(project.id, f, user);
        if (created) defectCodes.push(defect.code);
      }
      await save({
        failures: failures as any, summary: { tests: total, failures: failures.length },
        defectCodes: defectCodes as any,
        status: failures.length ? 'failed' : 'passed',
        note: `基于契约快照 v${snapshot.versionNo} 对 ${args.baseUrl} 完成属性化 Fuzz：`
          + `共生成 ${total} 个属性用例，失败项 ${failures.length} 个，其中 5xx 崩溃 ${crashes.length} 个`
          + (defectCodes.length ? `，已自动建缺陷 ${defectCodes.length} 个` : ''),
      });
      return run;
    } finally {
      rmSync(tmp, { recursive: true, force: true });
    }
  }
}
