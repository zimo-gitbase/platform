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

  /**
   * 长期双后端分层与代理策略说明：
   * - Control Plane (NestJS 原生)：项目/成员/能力自评/效果基准/测试计划/过程审计/环境自检等高频治理与查询接口
   * - Execution & Introspection Engine (Django 承载，NestJS 透明代理)：依赖 Python AST/SQLAlchemy/LLM/子进程驱动的生成与执行接口
   */
  getPolicy() {
    return {
      strategy: 'strangler-hybrid',
      upstream: this.base(),
      native_domains: [
        'GET /api/projects/:id/capability-audit',
        'GET /api/projects/:id/effectiveness',
        'GET /api/projects/:id/test-plan',
        'GET /api/projects/:id/process-audit',
        'GET /api/projects/:id/environment-check',
        'GET|POST|DELETE /api/projects/:id/members',
      ],
      proxied_execution_domains: [
        'POST /api/projects/:id/assertions/generate',
        'ALL /api/projects/:id/exploratory/:action',
        'POST /api/projects/:id/scenarios/generate',
        'GET|POST /api/projects/:id/test-levels',
        'ALL /api/testcases/:id/assertions/:action',
        'POST /api/requirements/:id/regenerate',
        'GET|POST /api/maintenance',
        'GET /api/scheduler/missed-runs',
        'GET|POST /api/projects/:id/elements/desktop',
        'GET /api/projects/:id/elements/page-object',
      ],
    };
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
