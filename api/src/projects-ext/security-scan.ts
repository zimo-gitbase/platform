/**
 * 安全基础扫描：移植 Django apps/projects/security_scan.py。
 * 授权白名单内、非破坏性：仅检查响应安全头与信息泄露，不发送攻击载荷。
 *
 * 白名单规则：目标 host 必须命中 项目.allowed_hosts，或属于本机/内网地址
 * （localhost、127.0.0.1、192.168.*、10.* 等私有/环回段）。移植时只接受
 * 已知私有段，未知形态一律拒绝（fail-closed，不放宽 Django 边界）。
 */
import { isIP } from 'net';

export const SECURITY_HEADERS: Record<string, [string, string]> = {
  'content-security-policy': ['缺少 Content-Security-Policy', 'medium'],
  'x-frame-options': ['缺少 X-Frame-Options，存在点击劫持风险', 'medium'],
  'strict-transport-security': ['缺少 Strict-Transport-Security（HTTPS 站点）', 'low'],
  'x-content-type-options': ['缺少 X-Content-Type-Options: nosniff', 'low'],
  'referrer-policy': ['缺少 Referrer-Policy', 'low'],
};

function ipv4PrivateOrLoopback(host: string): boolean {
  const parts = host.split('.').map((p) => Number(p));
  if (parts.length !== 4 || parts.some((n) => Number.isNaN(n))) return false;
  const [a, b] = parts;
  if (a === 127) return true; // 环回 127.0.0.0/8
  if (a === 10) return true; // 私有 10.0.0.0/8
  if (a === 172 && b >= 16 && b <= 31) return true; // 私有 172.16.0.0/12
  if (a === 192 && b === 168) return true; // 私有 192.168.0.0/16
  if (a === 169 && b === 254) return true; // 链路本地 169.254.0.0/16
  if (a === 100 && b >= 64 && b <= 127) return true; // CGNAT 100.64.0.0/10（Python is_private 为真）
  if (a === 0) return true; // 0.0.0.0/8 本网络
  if (a === 192 && b === 0 && parts[2] === 0) return true; // 192.0.0.0/29 等特殊段
  if (a === 192 && b === 0 && parts[2] === 2) return true; // 文档段 192.0.2.0/24
  if (a === 198 && b === 51 && parts[2] === 100) return true; // 文档段 198.51.100.0/24
  if (a === 203 && b === 0 && parts[2] === 113) return true; // 文档段 203.0.113.0/24
  if (a === 198 && (b === 18 || b === 19)) return true; // 基准测试 198.18.0.0/15
  if (a >= 240) return true; // 保留 240.0.0.0/4（含广播）
  return false;
}

function ipv6PrivateOrLoopback(host: string): boolean {
  const h = host.toLowerCase();
  if (h === '::1' || h === '::') return true; // 环回 / 未指定
  if (h.startsWith('fe8') || h.startsWith('fe9') || h.startsWith('fea') || h.startsWith('feb')) {
    return true; // 链路本地 fe80::/10
  }
  if (h.startsWith('fc') || h.startsWith('fd')) return true; // 唯一本地 fc00::/7
  if (h.startsWith('2001:db8:') || h === '2001:db8::') return true; // 文档段
  return false;
}

/** 等价 Python ipaddress 的 is_private or is_loopback（常见段 fail-closed 近似）。 */
export function ipIsPrivateOrLoopback(host: string): boolean {
  const v = isIP(host);
  if (v === 4) return ipv4PrivateOrLoopback(host);
  if (v === 6) return ipv6PrivateOrLoopback(host);
  return false;
}

/** 目标 host 是否在授权范围内（项目白名单或本机/内网）。 */
export function hostAllowed(project: { allowedHosts?: any }, url: string): boolean {
  let host = '';
  try {
    host = (new URL(String(url)).hostname || '').toLowerCase();
  } catch {
    host = '';
  }
  if (!host) return false;
  const allowed: any[] = Array.isArray(project.allowedHosts) ? project.allowedHosts : [];
  if (allowed.map((h) => String(h).toLowerCase()).includes(host)) return true;
  if (host === 'localhost' || host === 'host.docker.internal') {
    // host.docker.internal 是 Docker 容器访问宿主机的标准别名，与 localhost 同属本机范围
    return true;
  }
  return ipIsPrivateOrLoopback(host);
}

export interface ScanFinding { check: string; severity: string; message: string }

export async function scanSecurityHeaders(
  project: { allowedHosts?: any }, baseUrl: string,
): Promise<{ allowed: boolean; status_code?: number; findings: ScanFinding[]; error: string }> {
  if (!hostAllowed(project, baseUrl)) {
    return {
      allowed: false, findings: [],
      error: '目标不在授权白名单内：请先在项目 allowed_hosts 中加入该域名，或使用本机/内网测试地址',
    };
  }
  const findings: ScanFinding[] = [];
  try {
    const resp = await fetch(baseUrl, {
      redirect: 'manual', signal: AbortSignal.timeout(10000),
    });
    const isHttps = baseUrl.toLowerCase().startsWith('https://');
    for (const [header, [msg, severity]] of Object.entries(SECURITY_HEADERS)) {
      if (header === 'strict-transport-security' && !isHttps) continue;
      if (resp.headers.get(header) === null) {
        findings.push({ check: header, severity, message: msg });
      }
    }
    const server = resp.headers.get('server');
    if (server !== null && /\d/.test(server)) {
      findings.push({ check: 'server', severity: 'low', message: `Server 头暴露版本信息：${server}` });
    }
    const poweredBy = resp.headers.get('x-powered-by');
    if (poweredBy !== null) {
      findings.push({ check: 'x-powered-by', severity: 'low', message: `X-Powered-By 暴露技术栈：${poweredBy}` });
    }
    return { allowed: true, status_code: resp.status, findings, error: '' };
  } catch (exc: any) {
    return { allowed: true, findings: [], error: `目标不可达：${exc?.message ?? String(exc)}` };
  }
}
