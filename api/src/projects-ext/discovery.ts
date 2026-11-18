/**
 * 接口自动发现解析器：移植 Django apps/projects/discovery.py（纯解析部分）。
 * OpenAPI 解析 + 源码路由解析（Django/Flask/FastAPI 风格）+ Postman 集合解析。
 * DB 落库在 projects-ext.service.ts 的 discover() 中（update_or_create 按指纹）。
 */
import { createHash } from 'crypto';
import { pyTruthy } from './util';

export interface ParsedApi {
  method: string;
  path: string;
  summary: string;
  source: string;
  response_fields: Record<string, string>;
}

/** 指纹：sha256("METHOD path") 前 32 位（对应 discovery._fp）。 */
export function apiFingerprint(method: string, path: string): string {
  return createHash('sha256').update(`${method.toUpperCase()} ${path}`, 'utf-8').digest('hex').slice(0, 32);
}

/**
 * 从 OpenAPI 操作的成功响应里提取顶层字段 {名: 类型}（解一层 $ref）。
 * 供接口用例的结构层断言与契约快照 diff；取不到就返回空 dict（不臆造）。
 */
function responseFields(doc: any, op: any): Record<string, string> {
  if (!op || typeof op !== 'object') return {};
  const responses = op.responses || {};
  let resp: any = null;
  for (const code of ['200', '201', 'default']) {
    if (responses[code] && typeof responses[code] === 'object') {
      resp = responses[code];
      break;
    }
  }
  if (resp === null) {
    for (const [code, val] of Object.entries<any>(responses)) {
      if (String(code).startsWith('2') && val && typeof val === 'object') {
        resp = val;
        break;
      }
    }
  }
  if (!pyTruthy(resp)) return {};
  const content = resp.content || {};
  let media = content['application/json'];
  if (!pyTruthy(media)) {
    const values = Object.values<any>(content);
    media = values.length ? values[0] : {};
  }
  let schema = (media || {}).schema || {};
  if (schema && typeof schema === 'object' && '$ref' in schema) {
    const name = String(schema['$ref']).split('/').pop() as string;
    schema = (((doc?.components || {}).schemas || {})[name]) || {};
  }
  const props = (schema && typeof schema === 'object' ? schema.properties : null) || {};
  const fields: Record<string, string> = {};
  for (const [key, val] of Object.entries<any>(props)) {
    fields[key] = (val && typeof val === 'object' ? val.type : undefined) || 'unknown';
  }
  return fields;
}

/** 解析 OpenAPI 文档 -> 接口清单。doc 不是对象时抛错（对齐 Python AttributeError -> 500）。 */
export function parseOpenapi(doc: any): ParsedApi[] {
  if (!doc || typeof doc !== 'object' || Array.isArray(doc)) {
    const kind = Array.isArray(doc) ? 'list' : doc === null ? 'NoneType' : typeof doc;
    throw new Error(`'${kind}' object has no attribute 'get'`);
  }
  const apis: ParsedApi[] = [];
  for (const [path, item] of Object.entries<any>(doc.paths || {})) {
    if (!item || typeof item !== 'object') continue;
    for (const [method, op] of Object.entries<any>(item)) {
      if (!['get', 'post', 'put', 'patch', 'delete'].includes(method.toLowerCase())) continue;
      let summary = '';
      if (op && typeof op === 'object') summary = op.summary || op.operationId || '';
      apis.push({
        method: method.toUpperCase(), path, summary: String(summary).slice(0, 300),
        source: 'openapi', response_fields: responseFields(doc, op),
      });
    }
  }
  return apis;
}

const ROUTE_PATTERNS: RegExp[] = [
  /@(?:app|router|bp|blueprint)\.(get|post|put|patch|delete)\(\s*['"]([^'"]+)['"]/g,
  /path\(\s*['"]([^'"]+)['"]/g,
  /url\(\s*['"]([^'"]+)['"]/g,
  /(?:app|router)\.(get|post|put|patch|delete)\(\s*['"]([^'"]+)['"]/g,
];

/** 源码路由解析：与 Django ROUTE_PATTERNS 逐条对应（两捕获组=方法+路径，单组=GET+路径）。 */
export function parseSourceCode(code: string): ParsedApi[] {
  const apis: ParsedApi[] = [];
  const seen = new Set<string>();
  for (const pattern of ROUTE_PATTERNS) {
    pattern.lastIndex = 0;
    let m: RegExpExecArray | null;
    while ((m = pattern.exec(code)) !== null) {
      let method: string;
      let path: string;
      if (m.length - 1 === 2) {
        method = m[1].toUpperCase();
        path = m[2];
      } else {
        method = 'GET';
        path = m[1];
      }
      if (!path.startsWith('/')) path = '/' + path;
      const key = `${method} ${path}`;
      if (seen.has(key)) continue;
      seen.add(key);
      apis.push({ method, path, summary: '', source: 'source', response_fields: {} });
    }
  }
  return apis;
}

/** 等价 urllib.parse.urlparse(url).path（不含 query/fragment，不解码）。 */
export function urlPath(raw: string): string {
  let s = String(raw ?? '');
  const hashIdx = s.indexOf('#');
  if (hashIdx >= 0) s = s.slice(0, hashIdx);
  const qIdx = s.indexOf('?');
  if (qIdx >= 0) s = s.slice(0, qIdx);
  const schemeIdx = s.indexOf('://');
  if (schemeIdx >= 0) {
    const rest = s.slice(schemeIdx + 3);
    const slash = rest.indexOf('/');
    return slash >= 0 ? rest.slice(slash) : '';
  }
  if (s.startsWith('//')) {
    const rest = s.slice(2);
    const slash = rest.indexOf('/');
    return slash >= 0 ? rest.slice(slash) : '';
  }
  return s;
}

/** 解析 Postman Collection v2.x：递归 item，提取 method+path。 */
export function parsePostmanCollection(
  collection: any,
): Array<{ method: string; path: string; summary: string }> {
  const rows: Array<{ method: string; path: string; summary: string }> = [];
  const walk = (items: any): void => {
    for (const item of items || []) {
      if (item && Array.isArray(item.item) && item.item.length) {
        walk(item.item);
        continue;
      }
      const req = (item && item.request) || {};
      const method = String(req.method || 'GET').toUpperCase();
      const url = req.url || {};
      let path: string;
      if (typeof url === 'string') {
        path = urlPath(url) || '/';
      } else {
        const segments = url.path || [];
        path = segments.length
          ? '/' + segments.map((s: any) => String(s)).join('/')
          : urlPath(String(url.raw || '')) || '/';
      }
      rows.push({ method, path, summary: (item && item.name) ?? '' });
    }
  };
  walk(collection?.item);
  return rows;
}
