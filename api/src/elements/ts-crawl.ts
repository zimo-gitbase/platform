/**
 * TS 爬虫客户端（移植 Django apps/elements/ts_crawl.py）：
 * 把自动抓取交给 runner 的 /crawl 端点执行。
 * 基地址优先 CRAWLER_TS_URL，未设时复用 EXECUTOR_TS_URL（执行与爬取同一个服务）；
 * 令牌复用 EXECUTOR_TS_TOKEN。runner 不可用时编排层自动回退本地 Python 爬虫，
 * 行为与产出契约（JSONL 事件协议、入库结构身份）保持完全一致。
 */

export function baseUrl(): string {
  return (process.env.CRAWLER_TS_URL || process.env.EXECUTOR_TS_URL || '').replace(/\/+$/, '');
}

function headers(): Record<string, string> {
  const token = process.env.EXECUTOR_TS_TOKEN || '';
  return token ? { Authorization: `Bearer ${token}` } : {};
}

export async function available(): Promise<boolean> {
  const base = baseUrl();
  if (!base) return false;
  try {
    const resp = await fetch(`${base}/health`, {
      signal: AbortSignal.timeout(2000),
    });
    return resp.status === 200;
  } catch {
    return false;
  }
}

/** 启动 TS 爬虫，返回 crawl_id；失败返回空串。 */
export async function start(config: Record<string, any>): Promise<string> {
  const base = baseUrl();
  if (!base) return '';
  try {
    const resp = await fetch(`${base}/crawl`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', ...headers() },
      body: JSON.stringify({ config }),
      signal: AbortSignal.timeout(10000),
    });
    if (!resp.ok) return '';
    const data: any = await resp.json();
    return String(data?.crawl_id || '');
  } catch {
    return '';
  }
}

/** 拉取 TS 爬虫快照 {status, events, error}；失败返回 null。 */
export async function snapshot(crawlId: string): Promise<Record<string, any> | null> {
  try {
    const resp = await fetch(`${baseUrl()}/crawl/${crawlId}`, {
      headers: headers(),
      signal: AbortSignal.timeout(10000),
    });
    if (!resp.ok) return null;
    return (await resp.json()) as Record<string, any>;
  } catch {
    return null;
  }
}

/** 通知 TS 爬虫取消（尽力而为，失败忽略）。 */
export async function cancel(crawlId: string): Promise<void> {
  try {
    await fetch(`${baseUrl()}/crawl/${crawlId}/cancel`, {
      method: 'POST',
      headers: headers(),
      signal: AbortSignal.timeout(5000),
    });
  } catch {
    /* 与 Django 版一致：取消通知失败不外抛 */
  }
}
