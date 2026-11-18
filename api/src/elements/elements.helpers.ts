/**
 * 元素域纯函数层：移植 Django apps/elements/views.py 与 services.py 中的
 * 指纹、站点 base 计算、页面归并（独立页面单元）、存量区域推断、白名单校验
 * 与「元素库 -> 代码」转换。全部为无副作用函数，便于与 Django 行为逐项对齐。
 */
import { createHash } from 'crypto';
import { isIP } from 'net';

/** Django _fp：sha256 前 32 位十六进制。 */
export function fp(text: string): string {
  return createHash('sha256').update(text ?? '', 'utf-8').digest('hex').slice(0, 32);
}

/**
 * 等价 Python json.dumps(v, ensure_ascii=False, sort_keys=True)：
 * 容器分隔符 ', ' 与 ': '，对象键排序，非 ASCII 原样输出。
 * 用于结构身份键与点击路径键（与 Django 入库身份逐字一致）。
 */
export function pyJsonDumpsSorted(v: any): string {
  if (v === null || v === undefined) return 'null';
  if (typeof v === 'string') return JSON.stringify(v);
  if (typeof v === 'number' || typeof v === 'boolean') return JSON.stringify(v);
  if (Array.isArray(v)) return '[' + v.map((item) => pyJsonDumpsSorted(item)).join(', ') + ']';
  if (typeof v === 'object') {
    const keys = Object.keys(v).sort();
    const parts = keys.map((k) => `${JSON.stringify(k)}: ${pyJsonDumpsSorted(v[k])}`);
    return '{' + parts.join(', ') + '}';
  }
  return JSON.stringify(String(v));
}

/** 视图的结构身份键：「网址 + 点击路径 JSON」（Django crawler._handle_payload）。 */
export function structuralKey(url: string, clickPath: any): string {
  return `${url || ''}|${pyJsonDumpsSorted(clickPath || [])}`;
}

/** 页面所属站点框架的键：协议+域名+路径（去掉查询串与哈希路由）。 */
export function baseOf(url: string): string {
  const m = /^([a-zA-Z][a-zA-Z0-9+.-]*):\/\/([^/?#]*)([^?#]*)/.exec(url || '');
  if (m) return `${m[1]}://${m[2]}${m[3]}`;
  const path = (url || '').split(/[?#]/)[0];
  return `://${path}`;
}

/** 元素身份所用的最佳定位串：locators 里 score 最高者（Python max 取首个最大值）。 */
export function bestLocator(el: { locators?: any }): string {
  const locs = Array.isArray(el?.locators) ? el.locators : [];
  if (!locs.length) return '';
  let best = locs[0];
  for (const loc of locs) {
    if ((loc?.score ?? 0) > (best?.score ?? 0)) best = loc;
  }
  return `${best?.strategy ?? ''}:${best?.value ?? ''}`;
}

export function identityOf(el: { name?: string; locators?: any }): string {
  return `${el?.name ?? ''}|${bestLocator(el)}`;
}

/**
 * 把同 base 的视图按点击路径归并成「独立页面」单元（Django _page_units）：
 * 某视图是另一视图的「叠加状态」（弹窗等）时归到那个本页名下——判据是
 * click_path 为其延伸，且本页的元素在子状态里基本都还在。
 * pages 需含 id 与 clickPath；idsByPage 为 {pageId: Set<元素身份>}。
 * 返回 [[本页, [本页, 子状态...]], ...]，成员按 click_path 长度升序（本页在前）。
 */
export function pageUnits<T extends { id: number; clickPath?: any }>(
  plist: T[],
  idsByPage: Map<number, Set<string>>,
): Array<[T, T[]]> {
  const keys = (page: T): string[] =>
    (Array.isArray(page.clickPath) ? page.clickPath : []).map((s: any) => pyJsonDumpsSorted(s));
  const ordered = [...plist].sort(
    (a, b) => (Array.isArray(a.clickPath) ? a.clickPath.length : 0)
      - (Array.isArray(b.clickPath) ? b.clickPath.length : 0),
  );
  const keyed = new Map<number, string[]>(ordered.map((p) => [p.id, keys(p)]));
  const units = new Map<number, T[]>();
  for (const page of ordered) {
    const pk = keyed.get(page.id) as string[];
    const childIds = idsByPage.get(page.id) ?? new Set<string>();
    let root = page;
    for (const other of ordered) {
      if (other.id === page.id) continue;
      const ok = keyed.get(other.id) as string[];
      if (!(ok.length < pk.length && ok.every((v, i) => pk[i] === v))) continue;
      const parentIds = idsByPage.get(other.id) ?? new Set<string>();
      if (parentIds.size) {
        let overlap = 0;
        for (const idv of parentIds) if (childIds.has(idv)) overlap += 1;
        if (overlap >= 0.9 * parentIds.size) {
          root = other;
          break;
        }
      }
    }
    if (!units.has(root.id)) units.set(root.id, []);
    (units.get(root.id) as T[]).push(page);
  }
  const byId = new Map(plist.map((p) => [p.id, p]));
  return [...units.entries()].map(([rid, members]) => [byId.get(rid) as T, members]);
}

/**
 * 存量区域推断（Django _infer_page_regions）：div 侧边栏的元素曾被标成「主体」，
 * 按坐标+结构推断回导航/页头。门槛：元素须是多视图共有的框架元素（shared）；
 * 坐标完全落在贴边窄列/顶部条内；且同页同类候选成列出现（侧栏 ≥4、页头 ≥3）。
 * 返回 Map<elementId, 推断区域>。
 */
export function inferPageRegions(
  page: { shotVp?: any },
  els: Array<{ id: number; name?: string; locators?: any; region?: string; box?: any }>,
  sharedIds: Set<string>,
): Map<number, string> {
  const vp = Array.isArray(page.shotVp) ? page.shotVp : [];
  if (vp.length !== 2 || !vp[0] || !vp[1]) return new Map();
  const rail: typeof els = [];
  const top: typeof els = [];
  for (const el of els) {
    if (el.region && el.region !== '主体') continue;
    if (!sharedIds.has(identityOf(el))) continue;
    const box = el.box || {};
    const x = box.x ?? 0; const w = box.w ?? 0;
    const y = box.y ?? 0; const h = box.h ?? 0;
    if (w && ((x <= vp[0] * 0.17 && x + w <= vp[0] * 0.25)
      || (x >= vp[0] * 0.75 && x + w >= vp[0] * 0.97))) {
      rail.push(el);
    } else if (h && y <= vp[1] * 0.02 && y + h <= vp[1] * 0.13) {
      top.push(el);
    }
  }
  const inferred = new Map<number, string>();
  if (rail.length >= 4) for (const el of rail) inferred.set(el.id, '导航');
  if (top.length >= 3) for (const el of top) inferred.set(el.id, '页头');
  return inferred;
}

/** IPv4 私网/回环判定（对齐 Python ipaddress 的 is_private/is_loopback 常用段）。 */
function ipv4PrivateOrLoopback(ip: string): boolean {
  const parts = ip.split('.').map((s) => parseInt(s, 10));
  if (parts.length !== 4 || parts.some((n) => Number.isNaN(n) || n < 0 || n > 255)) return false;
  const [a, b] = parts;
  if (a === 127) return true; // loopback 127.0.0.0/8
  if (a === 10) return true; // 10.0.0.0/8
  if (a === 172 && b >= 16 && b <= 31) return true; // 172.16.0.0/12
  if (a === 192 && b === 168) return true; // 192.168.0.0/16
  if (a === 169 && b === 254) return true; // link-local
  if (a === 0) return true; // 0.0.0.0/8 本网络
  if (a === 100 && b >= 64 && b <= 127) return true; // CGNAT 100.64.0.0/10
  if (a === 198 && (b === 18 || b === 19)) return true; // 基准测试 198.18.0.0/15
  if (a >= 240) return true; // 保留段
  return false;
}

function ipv6PrivateOrLoopback(ip: string): boolean {
  const h = ip.toLowerCase();
  if (h === '::1') return true;
  // fc00::/7 唯一本地地址、fe80::/10 链路本地
  const first = parseInt(h.split(':')[0] || '0', 16);
  if (!Number.isNaN(first)) {
    if ((first & 0xfe00) === 0xfc00) return true;
    if ((first & 0xffc0) === 0xfe80) return true;
  }
  return false;
}

/**
 * 授权白名单校验（移植 apps/projects/security_scan.py 的 host_allowed）：
 * host 命中项目 allowed_hosts，或属于本机/内网地址（localhost、
 * host.docker.internal、私有 IP、回环 IP）才允许。
 */
export function hostAllowed(project: { allowedHosts?: any }, url: string): boolean {
  let host = '';
  try {
    host = (new URL(url).hostname || '').toLowerCase();
  } catch {
    return false;
  }
  if (!host) return false;
  const allowed = Array.isArray(project?.allowedHosts) ? project.allowedHosts : [];
  if (allowed.some((h: any) => String(h).toLowerCase() === host)) return true;
  if (host === 'localhost' || host === 'host.docker.internal') return true;
  const version = isIP(host);
  if (version === 4) return ipv4PrivateOrLoopback(host);
  if (version === 6) return ipv6PrivateOrLoopback(host);
  return false;
}

/** services.py 的 _safe_name：PO 属性名清洗。 */
export function safeName(name: string, idx: number): string {
  let cleaned = (name || '').replace(/[^0-9a-zA-Z_]/g, '_');
  if (!cleaned || /^[0-9]/.test(cleaned)) cleaned = `el_${idx}_${cleaned}`;
  return cleaned.slice(0, 60);
}

/** services.py 的 _locator_of：元素最佳定位 -> Playwright 定位串。 */
export function locatorOf(el: { locators?: any }): string {
  const locators = Array.isArray(el?.locators) ? el.locators : [];
  if (!locators.length) return '';
  let best = locators[0];
  for (const loc of locators) {
    if ((loc?.score ?? 0) > (best?.score ?? 0)) best = loc;
  }
  const strategy = best?.strategy ?? 'css';
  const value = best?.value ?? '';
  if (strategy === 'xpath') return `xpath=${value}`;
  if (strategy === 'text') return `text=${value}`;
  if (strategy === 'testid') return `[data-testid="${value}"]`;
  if (strategy === 'id') return String(value).startsWith('#') ? String(value) : `#${value}`;
  return String(value);
}

/** services.py 的 elements_for_code：元素库行 -> 代码生成入参（无定位的元素跳过）。 */
export function elementsForCode(
  elements: Array<{ name: string; semantic?: string; locators?: any }>,
): Array<Record<string, any>> {
  const rows: Array<Record<string, any>> = [];
  elements.forEach((el, i) => {
    const locator = locatorOf(el);
    if (locator) {
      rows.push({
        name: safeName(el.name, i),
        locator,
        semantic: el.semantic || '',
        locators: Array.isArray(el.locators) ? el.locators : [],
      });
    }
  });
  return rows;
}
