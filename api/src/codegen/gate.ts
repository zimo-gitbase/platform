/**
 * 生成物静态门禁：移植 Django apps/codegen/gate.py。
 * 1. 断言存在性（本地）：TS 须含 expect(，Python 须含 assert；
 * 2. TS 坏味道（本地）：硬编码等待 waitForTimeout；
 * 3. tsc --strict 编译（经 TS 执行服务 /check）：未配置/不可达时跳过、不拦截。
 * 未过抛 Error（文案与 Python ValueError 一致），由服务层按 Django 中间件口径转 500。
 */
import { checkSpec } from './ts-runner';

export async function checkGenerated(content: string, language: string): Promise<string[]> {
  const issues: string[] = [];
  if (language === 'ts') {
    if (!content.includes('expect(')) {
      issues.push('断言存在性：TS 代码没有任何 expect(...) 断言，疑似空转用例');
    }
    if (content.includes('waitForTimeout')) {
      issues.push('测试 lint：禁止硬编码等待 waitForTimeout，请改用自动等待或 expect 条件');
    }
    const diagnostics = await checkSpec(content);
    if (diagnostics) {
      for (const d of diagnostics.slice(0, 10)) {
        const where = `${d?.file ?? ''}:${d?.line ?? ''}:${d?.col ?? ''}`.replace(/^:+|:+$/g, '');
        issues.push(`tsc ${d?.code ?? ''} ${where} ${d?.message ?? ''}`.trim());
      }
    }
  } else {
    if (!content.includes('assert')) {
      issues.push('断言存在性：Python 代码没有任何 assert 断言，疑似空转用例');
    }
  }
  return issues;
}

export async function enforceGenerated(content: string, language: string): Promise<void> {
  const issues = await checkGenerated(content, language);
  if (issues.length) {
    throw new Error('生成物静态门禁未通过：' + issues.join('；'));
  }
}
