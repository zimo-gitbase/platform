"""生成物静态门禁（静态域方案 A）：平台生成的测试代码入库前先过检查，
拦住「有步骤、无断言」的空转用例与类型错误，不让生成管线的问题流到执行期。

检查项：
1. 断言存在性（本地，恒定执行）：TS 须含 expect(，Python 须含 assert；
2. TS 坏味道（本地）：硬编码等待 waitForTimeout；
3. tsc --strict 编译（经 TS 执行服务 /check）：服务未配置/不可达时跳过该项、不拦截。
门禁未过抛 ValueError，generate_for_testcase 的事务会回滚，不产生新版本。
"""
from __future__ import annotations


def check_generated(content: str, language: str) -> list[str]:
    issues: list[str] = []
    if language == "ts":
        if "expect(" not in content:
            issues.append("断言存在性：TS 代码没有任何 expect(...) 断言，疑似空转用例")
        if "waitForTimeout" in content:
            issues.append("测试 lint：禁止硬编码等待 waitForTimeout，请改用自动等待或 expect 条件")
        from apps.executions.ts_client import check_spec
        diagnostics = check_spec(content)
        if diagnostics:
            for d in diagnostics[:10]:
                where = f"{d.get('file', '')}:{d.get('line', '')}:{d.get('col', '')}".strip(":")
                issues.append(f"tsc {d.get('code', '')} {where} {d.get('message', '')}".strip())
    else:
        if "assert" not in content:
            issues.append("断言存在性：Python 代码没有任何 assert 断言，疑似空转用例")
    return issues


def enforce_generated(content: str, language: str) -> None:
    issues = check_generated(content, language)
    if issues:
        raise ValueError("生成物静态门禁未通过：" + "；".join(issues))
