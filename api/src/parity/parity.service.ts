import { Injectable } from '@nestjs/common';
import { Request, Response } from 'express';

/**
 * 兼容代理：把 Django 已实现、NestJS 尚未原生移植的新能力接口转发到 Django。
 * 目的：双后端对外契约一致，避免在 NestJS 里复制一套会分叉的业务逻辑。
 * 原生移植完成后可逐条删除本模块（见 README / 未完成任务 #20）。
 */
@Injectable()
export class ParityService {
  private base(): string {
    return (process.env.DJANGO_BASE_URL || 'http://127.0.0.1:8000').replace(/\/$/, '');
  }

  async forward(req: Request, res: Response): Promise<void> {
    const headers: Record<string, string> = { 'content-type': 'application/json' };
    const auth = req.headers.authorization;
    if (auth) headers.authorization = String(auth);
    const method = req.method.toUpperCase();
    const body = method === 'GET' || method === 'HEAD' ? undefined : JSON.stringify(req.body ?? {});
    try {
      const upstream = await fetch(this.base() + req.originalUrl, { method, headers, body });
      const buffer = Buffer.from(await upstream.arrayBuffer());
      res.status(upstream.status);
      res.setHeader('content-type', upstream.headers.get('content-type') || 'application/json');
      res.send(buffer);
    } catch (err: any) {
      res.status(502).json({ error: `Django 后端不可达（${this.base()}）：${err?.message || err}` });
    }
  }
}
