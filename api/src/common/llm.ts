import { Injectable } from '@nestjs/common';

/**
 * 大模型客户端（OpenAI 兼容，如 magpie 代理）——与 Django apps/core/llm.py 对等。
 * 配置走环境变量：MAGPIE_API_BASE、MAGPIE_API_KEY、MAGPIE_MODEL（可空，自动发现第一个模型并缓存）。
 * 所有调用失败一律返回 null，由调用方回退规则实现，绝不抛错阻断主流程。
 */
@Injectable()
export class LlmService {
  private modelCache: string | null = null;

  private base(): string {
    return (process.env.MAGPIE_API_BASE || '').replace(/\/+$/, '');
  }
  private key(): string {
    return process.env.MAGPIE_API_KEY || '';
  }
  configured(): boolean {
    return !!(this.base() && this.key());
  }
  private headers(): Record<string, string> {
    return { Authorization: `Bearer ${this.key()}`, 'Content-Type': 'application/json' };
  }

  async resolveModel(timeoutMs = 5000): Promise<string | null> {
    const envModel = process.env.MAGPIE_MODEL || '';
    if (envModel) return envModel;
    if (this.modelCache) return this.modelCache;
    if (!this.configured()) return null;
    try {
      const resp = await fetch(`${this.base()}/models`, {
        headers: this.headers(), signal: AbortSignal.timeout(timeoutMs),
      });
      if (!resp.ok) return null;
      const data: any = await resp.json();
      const first = data?.data?.[0]?.id;
      if (first) {
        this.modelCache = String(first);
        return this.modelCache;
      }
    } catch {
      return null;
    }
    return null;
  }

  async status(): Promise<{ configured: boolean; ok: boolean; model: string; note: string }> {
    if (!this.configured()) {
      return { configured: false, ok: false, model: '', note: '未配置 MAGPIE_API_BASE / MAGPIE_API_KEY' };
    }
    const model = await this.resolveModel();
    return {
      configured: true, ok: !!model, model: model || '',
      note: model ? '已连通' : '代理不可达或无可用模型',
    };
  }

  /** 多轮对话补全，返回纯文本；失败返回 null。messages 不含 system，本函数统一拼装。 */
  async chatText(system: string, messages: Array<{ role: string; content: string }>, timeoutSec = 120): Promise<string | null> {
    const model = await this.resolveModel();
    if (!model) return null;
    try {
      const resp = await fetch(`${this.base()}/chat/completions`, {
        method: 'POST', headers: this.headers(), signal: AbortSignal.timeout(timeoutSec * 1000),
        body: JSON.stringify({
          model,
          messages: [{ role: 'system', content: system }, ...messages],
          temperature: 0.3,
        }),
      });
      if (!resp.ok) return null;
      const data: any = await resp.json();
      const text = data?.choices?.[0]?.message?.content;
      return typeof text === 'string' && text.trim() ? text : null;
    } catch {
      return null;
    }
  }

  /** 单轮 JSON 补全：解析模型返回的 JSON（容忍代码围栏）；失败返回 null。 */
  async chatJson(system: string, user: string, timeoutSec = 60): Promise<any | null> {
    const text = await this.chatText(system, [{ role: 'user', content: user }], timeoutSec);
    if (!text) return null;
    const cleaned = text.replace(/```(?:json)?/gi, '').trim();
    try {
      return JSON.parse(cleaned);
    } catch {
      const start = cleaned.indexOf('{');
      const end = cleaned.lastIndexOf('}');
      if (start >= 0 && end > start) {
        try {
          return JSON.parse(cleaned.slice(start, end + 1));
        } catch {
          return null;
        }
      }
      return null;
    }
  }

  async currentModel(): Promise<string> {
    return (await this.resolveModel()) || '';
  }
}
