import { Injectable } from '@nestjs/common';
import { Prisma } from '@prisma/client';
import { PrismaService } from '../prisma/prisma.service';
import { LlmService } from '../common/llm';

type Tx = Prisma.TransactionClient;

/** 按需求智能生成用例（与 Django apps/requirements_mgmt/casegen.py 对等）：
 * LLM 语义生成优先（仅 kinds 未指定时）、规则四模板回退；
 * 生成的用例落 testcases 表（status=draft、版本 source=ai_generated）并挂钩需求当前版本；
 * 与本需求已有链接的同名用例跳过。 */
const TEMPLATES: Array<[string, string, string, string]> = [
  ['正向', '{title} - 正向主流程验证', '按需求描述的正常路径完整操作一遍', '结果与需求验收标准一致'],
  ['异常', '{title} - 空值与必填校验', '关键输入留空或缺失必填项后提交', '系统给出明确校验提示且不产生脏数据'],
  ['权限', '{title} - 未授权访问拦截', '以未登录或无权限角色访问该功能/接口', '被拒绝访问（401/403）且不泄露数据'],
  ['边界', '{title} - 边界与异常输入', '输入超长、特殊字符、极值等边界数据', '系统稳定处理不崩溃，给出合理提示'],
];

interface CasePlanItem {
  title: string;
  kind: string;
  step: string;
  expect: string;
}

@Injectable()
export class CasegenService {
  constructor(
    private readonly prisma: PrismaService,
    private readonly llm: LlmService,
  ) {}

  /** 大模型按需求最新版本内容生成贴合业务的用例；未配置/失败返回 null 走规则模板。 */
  private async llmCases(req: any): Promise<CasePlanItem[] | null> {
    if (!this.llm.configured()) return null;
    const version = await this.prisma.requirementVersion.findFirst({
      where: { requirementId: req.id },
      orderBy: { versionNo: 'desc' },
    });
    const body = version ? version.content : req.title;
    const result = await this.llm.chatJson(
      '你是资深测试工程师。根据需求生成 4-6 条测试用例，覆盖正向、异常、权限、边界。' +
        '只输出 JSON 数组，每项 {"title": "用例标题", "kind": "api 或 ui 或 app", ' +
        '"step": "操作步骤", "expect": "预期结果"}，不要输出其他文字。',
      `需求标题：${req.title}\n需求内容：\n${body.slice(0, 6000)}`,
    );
    if (!Array.isArray(result) || !result.length) return null;
    const cases: CasePlanItem[] = [];
    for (const item of result) {
      if (item && typeof item === 'object' && item.title) {
        cases.push({
          title: String(item.title).slice(0, 300),
          kind: ['api', 'ui', 'app'].includes(item.kind) ? item.kind : 'api',
          step: String(item.step ?? ''),
          expect: String(item.expect ?? ''),
        });
      }
    }
    return cases.length ? cases : null;
  }

  private async nextTestCaseCode(tx: Tx, projectId: number): Promise<string> {
    let n = (await tx.testCase.count({ where: { projectId } })) + 1;
    for (;;) {
      const code = `TC-${String(n).padStart(3, '0')}`;
      const exists = await tx.testCase.findFirst({ where: { projectId, code } });
      if (!exists) return code;
      n += 1;
    }
  }

  /** kinds 为 null（请求未带）时才走 LLM；带 kinds 时按中文类别筛规则模板。 */
  async generateCasesForRequirement(req: any, user: any, kinds: any = null) {
    return this.prisma.$transaction(async (tx) => {
      const existingLinks = await tx.requirementCaseLink.findMany({
        where: { requirementId: req.id },
        include: { testcase: { select: { title: true } } },
      });
      const existingTitles = new Set(existingLinks.map((l) => l.testcase.title));
      const llmItems = kinds == null ? await this.llmCases(req) : null;
      let plan: CasePlanItem[];
      if (llmItems) {
        plan = llmItems;
      } else {
        const selected = TEMPLATES.filter(
          (tpl) => kinds == null || kinds.includes(tpl[0]),
        );
        plan = selected.map((tpl) => ({
          title: tpl[1].replaceAll('{title}', req.title).slice(0, 300),
          kind: 'api',
          step: tpl[2],
          expect: tpl[3],
        }));
      }
      const created = [];
      for (const item of plan) {
        if (existingTitles.has(item.title)) continue;
        const testCase = await tx.testCase.create({
          data: {
            projectId: req.projectId,
            code: await this.nextTestCaseCode(tx, req.projectId),
            title: item.title,
            kind: item.kind,
            maintainerId: user?.id ?? null,
            iterationId: req.iterationId ?? null,
            currentVersion: 1,
            status: 'draft',
          },
        });
        await tx.testCaseVersion.create({
          data: {
            testcaseId: testCase.id,
            versionNo: 1,
            preconditions: `来源需求 ${req.code} v${req.currentVersion}`,
            steps: [{ step: item.step, expect: item.expect }],
            testData: {},
            source: 'ai_generated',
            createdById: user?.id ?? null,
          },
        });
        await tx.requirementCaseLink.create({
          data: {
            requirementId: req.id,
            requirementVersion: req.currentVersion,
            testcaseId: testCase.id,
            testcaseVersion: 1,
            createdById: user?.id ?? null,
          },
        });
        created.push(testCase);
      }
      return created;
    });
  }
}
