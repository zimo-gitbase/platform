/**
 * 轻量契约层：移植 Django apps/projects/contract.py。
 * OpenAPI 快照版本化 + 破坏性变更检测（oasdiff 式）。
 *
 * 破坏性变更定义（对已有消费方会直接打挂的改动）：
 * - 接口被删除；响应字段被删除；响应字段类型改变。
 * 新增接口/新增字段为兼容变更，只作信息提示。
 * 受影响用例：步骤文本里引用了被删接口路径的用例（生成时写入的步骤）。
 */
import { createHash } from 'crypto';
import { Injectable } from '@nestjs/common';
import { PrismaService } from '../prisma/prisma.service';
import { pyJsonDumps } from '../codegen/text-utils';
import { parseOpenapi } from './discovery';
import { isoOrNull, valueError } from './util';

export interface Endpoint {
  method: string;
  path: string;
  response_fields: Record<string, string>;
}

export interface DiffItem {
  kind: string;
  endpoint: string;
  path?: string;
  field?: string;
  text: string;
}

function sortKeysDeep(v: any): any {
  if (Array.isArray(v)) return v.map(sortKeysDeep);
  if (v && typeof v === 'object') {
    const out: Record<string, any> = {};
    for (const k of Object.keys(v).sort()) out[k] = sortKeysDeep(v[k]);
    return out;
  }
  return v;
}

/** 由 OpenAPI 文本抽端点清单（按 path、method 排序）；JSON 非法返回 null。 */
export function endpointsOf(openapiText: string): Endpoint[] | null {
  let doc: any;
  try {
    doc = JSON.parse(openapiText);
  } catch {
    return null;
  }
  let rows: ReturnType<typeof parseOpenapi>;
  try {
    rows = parseOpenapi(doc);
  } catch (exc: any) {
    // 对齐 Django：parse_openapi 的 AttributeError 直达中间件 -> 500「服务器内部错误：…」
    throw valueError(exc?.message ?? String(exc));
  }
  const endpoints: Endpoint[] = rows.map((r) => ({
    method: r.method, path: r.path, response_fields: r.response_fields || {},
  }));
  endpoints.sort((a, b) => (
    a.path < b.path ? -1 : a.path > b.path ? 1
      : a.method < b.method ? -1 : a.method > b.method ? 1 : 0
  ));
  return endpoints;
}

function hashEndpoints(endpoints: Endpoint[]): string {
  const canon = pyJsonDumps(sortKeysDeep(endpoints));
  return createHash('sha256').update(canon, 'utf-8').digest('hex');
}

/** 两版端点清单 -> {breaking, compatible}，条目为可读文本 + 结构化引用。 */
export function diffEndpoints(
  oldList: Endpoint[], newList: Endpoint[],
): { breaking: DiffItem[]; compatible: DiffItem[] } {
  const keyOf = (e: Endpoint) => JSON.stringify([e.method, e.path]);
  const oldMap = new Map<string, Endpoint>();
  for (const e of oldList) oldMap.set(keyOf(e), e);
  const newMap = new Map<string, Endpoint>();
  for (const e of newList) newMap.set(keyOf(e), e);
  const breaking: DiffItem[] = [];
  const compatible: DiffItem[] = [];
  for (const [key, e] of oldMap) {
    const label = `${e.method} ${e.path}`;
    const fresh = newMap.get(key);
    if (!fresh) {
      breaking.push({
        kind: 'endpoint_removed', endpoint: label, path: e.path,
        text: `接口被删除：${label}`,
      });
      continue;
    }
    const oldFields = e.response_fields || {};
    const newFields = fresh.response_fields || {};
    for (const [fname, ftype] of Object.entries(oldFields)) {
      if (!(fname in newFields)) {
        breaking.push({
          kind: 'field_removed', endpoint: label, path: e.path, field: fname,
          text: `响应字段被删除：${label} 的 ${fname}`,
        });
      } else if (newFields[fname] !== ftype && ftype !== 'unknown' && newFields[fname] !== 'unknown') {
        breaking.push({
          kind: 'field_type_changed', endpoint: label, path: e.path, field: fname,
          text: `响应字段类型改变：${label} 的 ${fname}（${ftype} → ${newFields[fname]}）`,
        });
      }
    }
    for (const fname of Object.keys(newFields)) {
      if (!(fname in oldFields)) {
        compatible.push({
          kind: 'field_added', endpoint: label,
          text: `响应新增字段：${label} 的 ${fname}`,
        });
      }
    }
  }
  for (const [key, e] of newMap) {
    if (!oldMap.has(key)) {
      compatible.push({
        kind: 'endpoint_added', endpoint: `${e.method} ${e.path}`,
        text: `新增接口：${e.method} ${e.path}`,
      });
    }
  }
  return { breaking, compatible };
}

@Injectable()
export class ContractService {
  constructor(private readonly prisma: PrismaService) {}

  /** 被删接口/字段波及的用例：步骤或标题里引用了该路径的用例（项目内小规模全扫）。 */
  async affectedCases(
    projectId: number, breaking: DiffItem[],
  ): Promise<Array<{ case_id: number; code: string; reason: string }>> {
    const paths = new Set(breaking.filter((b) => b.path).map((b) => b.path as string));
    if (!paths.size) return [];
    const cases = await this.prisma.testCase.findMany({
      where: { projectId }, orderBy: { id: 'asc' },
    });
    const hits: Array<{ case_id: number; code: string; reason: string }> = [];
    for (const c of cases) {
      const current = await this.prisma.testCaseVersion.findFirst({
        where: { testcaseId: c.id, versionNo: c.currentVersion },
      });
      const steps = current?.steps ?? [];
      const blob = pyJsonDumps(steps || []) + ' ' + (c.title || '');
      for (const b of breaking) {
        if (b.path && blob.includes(b.path)) {
          hits.push({ case_id: c.id, code: c.code, reason: b.text });
          break;
        }
      }
    }
    return hits;
  }

  /**
   * 导入 OpenAPI 后调用：内容变了才存新快照并算 diff；没变返回当前版本与空 diff。
   * JSON 非法（endpoints 为 null）返回 null。
   */
  async recordSnapshot(project: { id: number }, openapiText: string, user: any): Promise<any | null> {
    const endpoints = endpointsOf(openapiText);
    if (endpoints === null) return null;
    const digest = hashEndpoints(endpoints);
    const latest = await this.prisma.apiSpecSnapshot.findFirst({
      where: { projectId: project.id }, orderBy: { versionNo: 'desc' },
    });
    if (latest && latest.specHash === digest) {
      return {
        version_no: latest.versionNo, changed: false,
        breaking: [], compatible: [], affected_cases: [],
      };
    }
    const previous: Endpoint[] = latest ? ((latest.endpoints as any) || []) : [];
    const diff = diffEndpoints(previous, endpoints);
    const snap = await this.prisma.apiSpecSnapshot.create({
      data: {
        projectId: project.id,
        versionNo: latest ? latest.versionNo + 1 : 1,
        specHash: digest, endpoints: endpoints as any,
        rawSpec: openapiText || '', createdById: user?.id ?? null,
      },
    });
    return {
      version_no: snap.versionNo, changed: true,
      breaking: diff.breaking, compatible: diff.compatible,
      affected_cases: await this.affectedCases(project.id, diff.breaking),
    };
  }

  /** 契约页数据：快照版本列表 + 最近一次变更的 diff（相对上一版）。 */
  async contractOverview(project: { id: number }): Promise<any> {
    const snaps = await this.prisma.apiSpecSnapshot.findMany({
      where: { projectId: project.id }, orderBy: { versionNo: 'desc' }, take: 10,
    });
    const overview: any = {
      snapshots: snaps.map((s) => ({
        version_no: s.versionNo,
        endpoints: Array.isArray(s.endpoints) ? (s.endpoints as any[]).length : 0,
        created_at: isoOrNull(s.createdAt),
      })),
      latest_diff: null,
    };
    if (snaps.length) {
      const latest = snaps[0];
      const previous: Endpoint[] = snaps.length > 1 ? ((snaps[1].endpoints as any) || []) : [];
      const diff = diffEndpoints(previous, (latest.endpoints as any) || []);
      overview.latest_diff = {
        from_version: snaps.length > 1 ? snaps[1].versionNo : null,
        to_version: latest.versionNo,
        breaking: diff.breaking, compatible: diff.compatible,
        affected_cases: await this.affectedCases(project.id, diff.breaking),
      };
    }
    return overview;
  }
}
