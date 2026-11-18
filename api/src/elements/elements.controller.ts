/**
 * 元素域控制器：与 Django apps/elements/views.py + config/urls.py 契约对等。
 * 路由（urls.py 实际定义）：
 *   POST /api/assets/elements/sync
 *   GET  /api/projects/:projectId/elements/
 *   POST /api/projects/:projectId/elements/generate-case
 *   POST /api/projects/:projectId/elements/pages/:pageId/delete
 *   GET|POST /api/projects/:projectId/elements/pages/:pageId/screenshot
 *   POST /api/projects/:projectId/elements/navigation/delete-all
 *   POST /api/projects/:projectId/elements/delete-all
 *   POST /api/projects/:projectId/elements/crawl
 *   GET  /api/projects/:projectId/elements/crawl/:jobId
 *   GET  /api/projects/:projectId/elements/crawl/:jobId/stream (SSE)
 *   POST /api/projects/:projectId/elements/crawl/:jobId/cancel
 */
import {
  Body, Controller, Get, Param, Post, Query, Req, Res,
} from '@nestjs/common';
import { Request, Response } from 'express';
import { AuthService } from '../auth/auth.service';
import { ApiError } from '../common/api-exception.filter';
import { parseId } from '../testcases/testcases.service';
import { pyInt } from '../codegen/text-utils';
import { ElementsService } from './elements.service';
import { CrawlService } from './crawl.service';

const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));

/** 插件元素回传：POST /api/assets/elements/sync（幂等 upsert）。 */
@Controller('assets/elements')
export class AssetsElementsController {
  constructor(private readonly elements: ElementsService) {}

  @Post('sync')
  async sync(@Body() body: any) {
    return this.elements.syncElements(body || {});
  }
}

@Controller('projects/:projectId/elements')
export class ProjectElementsController {
  constructor(
    private readonly elements: ElementsService,
    private readonly crawl: CrawlService,
    private readonly auth: AuthService,
  ) {}

  /** 项目元素库列表：页面/视图分组 + 全局框架共有组。 */
  @Get()
  async list(@Param('projectId') projectId: string) {
    return this.elements.listElements(parseId(projectId));
  }

  /** 从元素库生成 UI 用例 + PO 代码（201）。 */
  @Post('generate-case')
  async generateCase(
    @Param('projectId') projectId: string,
    @Req() req: any,
    @Body() body: any,
    @Res() res: Response,
  ) {
    const id = parseId(projectId);
    await this.elements.getProjectOr404(id);
    const operator = req.user ?? (await this.auth.operator());
    const created = await this.elements.generateCase(id, body || {}, operator);
    return res.status(201).json(created);
  }

  /** 删除单个页面/视图及其全部元素。 */
  @Post('pages/:pageId/delete')
  async deletePage(
    @Param('projectId') projectId: string,
    @Param('pageId') pageId: string,
  ) {
    return this.elements.deletePage(parseId(projectId), parseId(pageId));
  }

  /** 视图截图（JPEG 原始字节）；Django 视图不限方法，GET/POST 均可。 */
  @Get('pages/:pageId/screenshot')
  async screenshotGet(
    @Param('projectId') projectId: string,
    @Param('pageId') pageId: string,
    @Res() res: Response,
  ) {
    return this.sendScreenshot(projectId, pageId, res);
  }

  @Post('pages/:pageId/screenshot')
  async screenshotPost(
    @Param('projectId') projectId: string,
    @Param('pageId') pageId: string,
    @Res() res: Response,
  ) {
    return this.sendScreenshot(projectId, pageId, res);
  }

  private async sendScreenshot(projectId: string, pageId: string, res: Response) {
    const data = await this.elements.pageScreenshot(parseId(projectId), parseId(pageId));
    res.status(200).set('Content-Type', 'image/jpeg').send(data);
  }

  /** 一键删除全部「导航」区域元素。 */
  @Post('navigation/delete-all')
  async deleteNavigation(@Param('projectId') projectId: string) {
    return this.elements.deleteNavigationElements(parseId(projectId));
  }

  /** 一键清空本项目全部视图与元素。 */
  @Post('delete-all')
  async deleteAll(@Param('projectId') projectId: string) {
    return this.elements.deleteAllElements(parseId(projectId));
  }

  /** 发起自动抓取（任务化）：立即建任务返回 job_id（201）。 */
  @Post('crawl')
  async startCrawl(
    @Param('projectId') projectId: string,
    @Body() body: any,
    @Res() res: Response,
  ) {
    const id = parseId(projectId);
    const project = await this.elements.getProjectOr404(id);
    const data = body || {};
    const result = await this.crawl.startCrawl(
      project,
      data.start_url ?? '',
      pyInt(data.max_pages || 30),
      pyInt(data.max_depth || 3),
      data.username ?? '',
      data.password ?? '',
      pyInt(data.timeout_seconds || 300),
    );
    if (!result.ok) throw new ApiError(result.error || '抓取失败', 400);
    return res.status(201).json(result);
  }

  /** 抓取任务快照（含全部进度事件），供前端轮询兜底与结果展示。 */
  @Get('crawl/:jobId')
  async crawlJob(
    @Param('projectId') projectId: string,
    @Param('jobId') jobId: string,
  ) {
    const job = await this.crawl.getJobOr404(parseId(projectId), parseId(jobId));
    return this.crawl.jobSnapshot(job as any);
  }

  /** 停止抓取任务。 */
  @Post('crawl/:jobId/cancel')
  async crawlCancel(
    @Param('projectId') projectId: string,
    @Param('jobId') jobId: string,
  ) {
    const result = await this.crawl.cancelCrawl(parseId(projectId), parseId(jobId));
    if (!result.ok) throw new ApiError(result.error || '停止失败', 400);
    return result;
  }

  /**
   * SSE 进度流：先补发已产生的事件，再实时推送新事件，任务结束自动关闭。
   * 事件格式与 Django crawl_stream_view 一致：data: {json}\n\n，10 秒心跳注释。
   */
  @Get('crawl/:jobId/stream')
  async crawlStream(
    @Param('projectId') projectId: string,
    @Param('jobId') jobId: string,
    @Query('from') from: string,
    @Req() req: Request,
    @Res() res: Response,
  ) {
    const pid = parseId(projectId);
    const jid = parseId(jobId);
    await this.crawl.getJobOr404(pid, jid); // 404 语义与 Django 一致（先校验再开流）
    let idx = Number.parseInt(from ?? '0', 10);
    if (Number.isNaN(idx)) idx = 0;
    res.status(200).set({
      'Content-Type': 'text/event-stream',
      'Cache-Control': 'no-cache',
      'X-Accel-Buffering': 'no',
    });
    let closed = false;
    req.on('close', () => { closed = true; });
    let lastBeat = Date.now();
    while (!closed) {
      const job = await this.crawl.getJobOr404(pid, jid);
      const events = Array.isArray(job.events) ? job.events : [];
      while (idx < events.length) {
        res.write(`data: ${JSON.stringify(events[idx])}\n\n`);
        idx += 1;
      }
      if (job.status !== 'running' && idx >= events.length) {
        res.write(`data: ${JSON.stringify({ type: 'end', status: job.status })}\n\n`);
        res.end();
        return;
      }
      if (Date.now() - lastBeat > 10000) {
        res.write(': ping\n\n');
        lastBeat = Date.now();
      }
      await sleep(500);
    }
    res.end();
  }
}
