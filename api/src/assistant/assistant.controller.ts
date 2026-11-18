/**
 * AI 助手入口：与 Django apps/core/assistant_views.py assistant_chat_view 契约对等。
 * project_id 服务端强制（助手按当前项目隔离数据）；校验失败按 ValueError 口径
 * 返回 500「服务器内部错误：…」（ApiErrorMiddleware 对等），项目不存在 404。
 */
import { All, Body, Controller, Req } from '@nestjs/common';
import { PrismaService } from '../prisma/prisma.service';
import { notFound } from '../testcases/testcases.service';
import { AssistantService } from './assistant.service';
import { valueError } from '../projects-ext/util';

@Controller('assistant')
export class AssistantController {
  constructor(
    private readonly service: AssistantService,
    private readonly prisma: PrismaService,
  ) {}

  @All('chat')
  async chat(@Req() req: any, @Body() body: any) {
    if (req.method !== 'POST') throw valueError('仅支持 POST');
    const data = body || {};
    const projectIdRaw = data.project_id;
    if (!projectIdRaw) throw valueError('需要 project_id（助手按当前项目隔离数据）');
    const question = String(data.question || '').trim();
    if (!question) throw valueError('需要 question');
    const projectId = Number(projectIdRaw);
    if (!Number.isInteger(projectId)) {
      throw valueError(`Field 'id' expected a number but got '${String(projectIdRaw)}'.`);
    }
    const project = await this.prisma.project.findUnique({ where: { id: projectId } });
    if (!project) throw notFound();
    return this.service.ask(project, question, data.history || []);
  }
}
