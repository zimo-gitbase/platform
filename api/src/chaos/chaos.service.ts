/**
 * 容错域：移植 Django apps/chaos/services.py。
 * Principles of Chaos 四步环：稳态基线 → 经 Toxiproxy 注入网络故障 → 观测 → 清理恢复。
 * 爆炸半径控制：目标必须命中项目白名单或本机/内网；代理只监听 127.0.0.1 高位端口；
 * 无论成败 finally 必删代理，不留残留。Toxiproxy 守护未运行时若本机有二进制则由
 * 平台拉起（tools/toxiproxy/ 或 TOXIPROXY_BIN），API 默认 http://127.0.0.1:8474。
 */
import { Injectable } from '@nestjs/common';
import { spawn } from 'child_process';
import { existsSync, openSync } from 'fs';
import { join } from 'path';
import { PrismaService } from '../prisma/prisma.service';
import { hostAllowed } from '../projects-ext/security-scan';
import { whichSync } from '../projects-ext/util';
import { pyInt } from '../codegen/text-utils';
import { platformRoot, toolsDir } from '../perf/perf.service';

export const DEFAULT_API = 'http://127.0.0.1:8474';
export const LISTEN_BASE_PORT = 18600;

function findToxiproxyBinary(): string | null {
  if ('TOXIPROXY_BIN' in process.env) {
    const p = process.env.TOXIPROXY_BIN;
    return p && existsSync(p) ? p : null;
  }
  const cand = join(toolsDir(), 'toxiproxy', 'toxiproxy-server');
  if (existsSync(cand)) return cand;
  return whichSync('toxiproxy-server') || whichSync('toxiproxy');
}

function apiBase(): string {
  return (process.env.TOXIPROXY_URL || DEFAULT_API).replace(/\/+$/, '');
}

async function apiAlive(base: string): Promise<boolean> {
  try {
    const resp = await fetch(`${base}/proxies`, { signal: AbortSignal.timeout(2000) });
    return resp.status === 200;
  } catch {
    return false;
  }
}

const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));

@Injectable()
export class ChaosService {
  constructor(private readonly prisma: PrismaService) {}

  private async ensureServer(): Promise<{ base: string | null; error: string }> {
    const base = apiBase();
    if (await apiAlive(base)) return { base, error: '' };
    const binary = findToxiproxyBinary();
    if (!binary) {
      return {
        base: null,
        error: '未找到 Toxiproxy：从 GitHub Shopify/toxiproxy releases 下载 toxiproxy-server 放 '
          + 'platform/tools/toxiproxy/，或设置 TOXIPROXY_BIN / TOXIPROXY_URL 指向已运行的守护',
      };
    }
    let host = '127.0.0.1';
    let port = '8474';
    try {
      const parsed = new URL(base);
      host = parsed.hostname || '127.0.0.1';
      port = String(parsed.port || 8474);
    } catch { /* 用默认 */ }
    const logPath = join(platformRoot(), '.toxiproxy.log');
    try {
      const fd = openSync(logPath, 'a');
      const child = spawn(binary, ['-host', host, '-port', port], {
        detached: true, stdio: ['ignore', fd, fd],
      });
      child.unref();
    } catch (exc: any) {
      return { base: null, error: `Toxiproxy 启动失败：${exc?.message ?? String(exc)}` };
    }
    for (let i = 0; i < 20; i++) {
      if (await apiAlive(base)) return { base, error: '' };
      await sleep(500);
    }
    return { base: null, error: 'Toxiproxy 已拉起但 10 秒内 API 未就绪，见 .toxiproxy.log' };
  }

  private async measure(url: string, timeoutS = 20): Promise<{ ms: number; status: number | null; error: string }> {
    const started = Date.now();
    try {
      const resp = await fetch(url, { signal: AbortSignal.timeout(timeoutS * 1000) });
      await resp.arrayBuffer();
      return { ms: Math.round((Date.now() - started) * 10) / 10, status: resp.status, error: '' };
    } catch (exc: any) {
      return {
        ms: Math.round((Date.now() - started) * 10) / 10, status: null,
        error: `${exc?.name ?? 'Error'}: ${exc?.message ?? String(exc)}`.slice(0, 200),
      };
    }
  }

  private toxicPayload(toxicType: string, params: Record<string, any>): Record<string, any> {
    let attrs: Record<string, number>;
    if (toxicType === 'latency') {
      attrs = { latency: pyInt(params.latency_ms ?? 500), jitter: pyInt(params.jitter_ms ?? 0) };
    } else if (toxicType === 'bandwidth') {
      attrs = { rate: pyInt(params.rate_kbps ?? 64) };
    } else if (toxicType === 'timeout') {
      attrs = { timeout: pyInt(params.timeout_ms ?? 0) };
    } else if (toxicType === 'slicer') {
      attrs = {
        average_size: pyInt(params.average_size ?? 512),
        size_variation: pyInt(params.size_variation ?? 256),
        delay: pyInt(params.delay_ms ?? 50),
      };
    } else {
      throw new Error(`未知 toxic 类型：${toxicType}`);
    }
    return { type: toxicType, stream: 'downstream', toxicity: 1.0, attributes: attrs };
  }

  async runChaos(project: any, args: {
    name: string; targetUrl: string; toxicType: string;
    params?: Record<string, any>; expectation?: Record<string, any>; user?: any;
  }): Promise<any> {
    const params = args.params || {};
    const expectation = args.expectation || { mode: 'completes' };
    const created = await this.prisma.chaosRun.create({
      data: {
        projectId: project.id, name: args.name || '故障演练', targetUrl: args.targetUrl,
        toxicType: args.toxicType, params, expectation, status: 'running',
        observed: {}, createdById: args.user?.id ?? null,
      },
    });
    const run: any = {
      id: created.id, projectId: project.id, name: args.name || '故障演练',
      targetUrl: args.targetUrl, toxicType: args.toxicType, params, expectation,
      status: 'running', observed: {} as Record<string, any>, note: '',
      createdAt: created.createdAt,
    };
    const save = async () => {
      await this.prisma.chaosRun.update({
        where: { id: run.id },
        data: { status: run.status, observed: run.observed, note: run.note },
      });
    };
    if (!hostAllowed(project, args.targetUrl)) {
      run.status = 'skipped';
      run.note = '目标不在授权白名单内：故障注入只允许项目 allowed_hosts 中的域名或本机/内网测试地址';
      await save();
      return run;
    }
    const { base, error } = await this.ensureServer();
    if (!base) {
      run.status = 'skipped';
      run.note = error;
      await save();
      return run;
    }
    const parsed = new URL(args.targetUrl);
    const upstreamHost = parsed.hostname || '';
    const upstreamPort = parsed.port
      ? Number(parsed.port)
      : (parsed.protocol === 'https:' ? 443 : 80);
    let path = parsed.pathname || '/';
    if (parsed.search) path += parsed.search;
    const proxyName = `chaos-${run.id}-${Math.floor(Date.now() / 1000) % 100000}`;
    let listenPort: number | null = null;
    let proxyCreated = false;
    try {
      const baseline = await this.measure(args.targetUrl);
      run.observed = {
        baseline_ms: baseline.ms, baseline_status: baseline.status,
        baseline_error: baseline.error,
      };
      for (let offset = 0; offset < 20; offset++) {
        const candidate = LISTEN_BASE_PORT + ((run.id * 7 + offset) % 20);
        const resp = await fetch(`${base}/proxies`, {
          method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            name: proxyName, listen: `127.0.0.1:${candidate}`,
            upstream: `${upstreamHost}:${upstreamPort}`,
          }),
          signal: AbortSignal.timeout(5000),
        });
        if (resp.status === 201 || resp.status === 200) {
          listenPort = candidate;
          proxyCreated = true;
          break;
        }
      }
      if (!proxyCreated) {
        run.status = 'error';
        run.note = 'Toxiproxy 创建代理失败（监听端口段被占用或服务异常）';
        await save();
        return run;
      }
      const tox = await fetch(`${base}/proxies/${proxyName}/toxics`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(this.toxicPayload(args.toxicType, params)),
        signal: AbortSignal.timeout(5000),
      });
      if (tox.status !== 200 && tox.status !== 201) {
        run.status = 'error';
        run.note = `Toxiproxy 添加 toxic 失败（${tox.status}）：${(await tox.text()).slice(0, 300)}`;
        return run;
      }
      const faultUrl = `${parsed.protocol}//127.0.0.1:${listenPort}${path}`;
      const fault = await this.measure(faultUrl);
      Object.assign(run.observed, {
        fault_ms: fault.ms, fault_status: fault.status,
        fault_error: fault.error, listen_port: listenPort,
      });
      const mode = expectation.mode ?? 'completes';
      const maxMs = expectation.max_ms ?? null;
      if (mode === 'fails_fast') {
        const ok = Boolean(fault.error) && (maxMs === null || fault.ms <= Number(maxMs));
        run.status = ok ? 'passed' : 'failed';
        run.note = ok ? '故障下请求如期快速失败'
          : '故障下请求未在预期时间内失败（可能挂死或意外成功），不符合快速失败预期';
      } else {
        let ok = !fault.error && fault.status !== null;
        if (ok && maxMs !== null) ok = fault.ms <= Number(maxMs);
        run.status = ok ? 'passed' : 'failed';
        run.note = ok
          ? '故障注入后请求仍完成' + (maxMs ? `，耗时 ${fault.ms}ms 在上限 ${maxMs}ms 内` : '')
          : `故障注入后请求未按预期完成：${fault.error || fault.status}`;
      }
      return run;
    } finally {
      if (proxyCreated) {
        try {
          await fetch(`${base}/proxies/${proxyName}`, {
            method: 'DELETE', signal: AbortSignal.timeout(5000),
          });
          run.observed.cleaned = true;
        } catch {
          run.observed.cleaned = false;
        }
        await save();
      }
    }
  }

  async listRuns(projectId: number): Promise<any[]> {
    const rows = await this.prisma.chaosRun.findMany({
      where: { projectId },
      orderBy: [{ createdAt: 'desc' }, { id: 'desc' }],
      take: 50,
    });
    return rows.map((r) => this.serialize(r));
  }

  serialize(run: any): Record<string, any> {
    return {
      id: run.id, name: run.name, target_url: run.targetUrl,
      toxic_type: run.toxicType, params: run.params, expectation: run.expectation,
      status: run.status, observed: run.observed, note: run.note,
      created_at: run.createdAt ? new Date(run.createdAt).toISOString() : null,
    };
  }
}
