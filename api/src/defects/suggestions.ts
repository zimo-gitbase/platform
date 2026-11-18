import { Injectable } from '@nestjs/common';
import type { Defect } from '@prisma/client';
import { PrismaService } from '../prisma/prisma.service';
import { LlmService } from '../common/llm';

/**
 * 修复建议——与 Django apps/defects/suggestions.py 对等：
 * 优先大模型分析（有执行证据且 LLM 已配置时），失败/未配置回退规则匹配；
 * 只给建议，绝不抛错阻断缺陷详情主流程。
 */
const CAUSE_RULES: Array<[string, string]> = [
  ['assert', '断言不符：接口实际返回与用例预期不一致，优先核对接口实现与需求/契约是否变更'],
  ['ConnectionError', '连接失败：被测服务未启动或地址/端口不对，先查环境再查代码'],
  ['Timeout', '超时：被测服务响应慢或网络问题，查服务负载与慢查询'],
  ['404', '接口返回 404：路径变更、未部署或路由未注册，核对最新接口清单'],
  ['500', '接口返回 500：服务端异常，查被测服务日志堆栈定位'],
  ['SyntaxError', '生成代码语法错误：属用例代码问题，在代码页修正后重新执行'],
];

const DEFAULT_STEPS = [
  '1. 按 BUG 复现步骤在测试环境稳定复现',
  '2. 对照关联需求的当前版本，确认预期行为是否已变更',
  '3. 在被测项目中修复根因（平台只给建议，不直接改被测代码）',
  '4. 部署到测试环境后，用下方回归用例重新执行验证',
  '5. 验证通过后将 BUG 状态改为已验证/关闭',
];

interface LlmPart {
  possible_causes: string[];
  steps: string[];
}

@Injectable()
export class SuggestionsService {
  constructor(
    private readonly prisma: PrismaService,
    private readonly llm: LlmService,
  ) {}

  private async llmSuggestion(defect: Defect, evidenceText: string): Promise<LlmPart | null> {
    if (!this.llm.configured() || !evidenceText) return null;
    try {
      const result: any = await this.llm.chatJson(
        '你是资深测试与开发工程师。根据缺陷标题与执行日志分析根因并给修复建议。' +
          '只输出 JSON 对象 {"possible_causes": ["根因1", ...], "steps": ["步骤1", ...]}，不要输出其他文字。',
        `缺陷：${defect.code} ${defect.title}\n执行日志节选：\n${evidenceText.slice(0, 3000)}`,
      );
      if (result && typeof result === 'object' && result.possible_causes) {
        return {
          possible_causes: (Array.isArray(result.possible_causes) ? result.possible_causes : [])
            .map((x: unknown) => String(x)).slice(0, 5),
          steps: (Array.isArray(result.steps) ? result.steps : [])
            .map((x: unknown) => String(x)).slice(0, 6),
        };
      }
    } catch {
      // LLM 失败回退规则分析，绝不阻断
    }
    return null;
  }

  async buildFixSuggestion(defect: Defect): Promise<Record<string, unknown>> {
    let evidenceText = '';
    const link = await this.prisma.caseDefectLink.findFirst({
      where: { defectId: defect.id }, orderBy: { id: 'asc' }, include: { executionResult: true },
    });
    if (link?.executionResult) {
      const evidence = (link.executionResult.evidence ?? {}) as Record<string, unknown>;
      const output = evidence.output ?? '';
      evidenceText = (typeof output === 'string' ? output : String(output)).slice(0, 4000);
    }
    const llmPart = await this.llmSuggestion(defect, evidenceText);
    let causes: string[];
    if (llmPart) {
      causes = llmPart.possible_causes;
    } else {
      const lower = evidenceText.toLowerCase();
      causes = CAUSE_RULES.filter(([key]) => lower.includes(key.toLowerCase())).map(([, msg]) => msg);
      if (!causes.length) {
        causes = ['未从日志匹配到已知模式：请按复现步骤手工定位，补充日志后重新分析'];
      }
    }
    const caseLinks = await this.prisma.caseDefectLink.findMany({
      where: { defectId: defect.id }, orderBy: { id: 'asc' }, include: { testcase: true },
    });
    const regression = caseLinks.map((l) => ({ id: l.testcase.id, code: l.testcase.code }));
    const steps = llmPart && llmPart.steps.length ? llmPart.steps : DEFAULT_STEPS;
    return {
      summary: `缺陷 ${defect.code} 的修复建议（${llmPart ? '大模型分析' : '规则分析'}生成，修复后必须回归验证）`,
      possible_causes: causes,
      steps,
      regression_testcases: regression,
    };
  }
}
