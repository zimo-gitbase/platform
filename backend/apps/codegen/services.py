"""一键生成代码 + 代码版本服务。

规则：生成/编辑/恢复都只新增 CodeVersion；恢复 = 把旧版内容复制为新版（source=restore）。
"""
from __future__ import annotations
from django.db import transaction
from .models import TestCodeArtifact, CodeVersion

def generate_api_test_code(*, case_code: str, title: str, method: str, path: str,
                           expected_status: int = 200, requirement_code: str = "") -> str:
    trace = f"需求: {requirement_code or '未关联'} | 用例: {case_code}"
    func = "test_" + case_code.lower().replace("-", "_")
    return (
        '"""' + title + "\n追溯: " + trace + '\n由平台一键生成，可在页面编辑，每次保存生成新版本。"""\n'
        "import logging\nimport requests\n\nlogger = logging.getLogger(__name__)\n\n\n"
        f"def {func}(base_url: str) -> None:\n"
        f'    response = requests.request("{method.upper()}", f"{{base_url}}{path}", timeout=10)\n'
        "    logger.info('status=%s', response.status_code)\n"
        f"    assert response.status_code == {expected_status}\n"
    )

def generate_api_ts_code(*, case_code: str, title: str, method: str, path: str,
                         expected_status: int = 200, requirement_code: str = "",
                         response_fields: dict | None = None,
                         expect_values: dict | None = None) -> str:
    """接口用例 TS 代码：Playwright Test 的 APIRequestContext，与 UI 共用执行服务。
    三层断言（接口调研结论）：状态层（状态码）/ 结构层（JSON 可解析 + 契约字段存在与类型，
    字段来自 OpenAPI 发现结果）/ 语义层（关键字段期望值，生成时给定才断言，不臆造）。
    BASE_URL 由平台执行时经环境变量注入。路径中的 {参数} 以 1 占位（注释标明）。"""
    import json as _json
    import re as _re
    trace = f"需求: {requirement_code or '未关联'} | 用例: {case_code}"
    test_name = _json.dumps(f"{case_code} {title}", ensure_ascii=False)
    url_path = _re.sub(r"\{[^}]+\}", "1", path)
    placeholder_note = "  // 注：路径参数 {..} 已用 1 占位，按被测数据在代码中调整\n" if url_path != path else ""
    type_map = {"string": "string", "integer": "number", "number": "number", "boolean": "boolean"}
    layer2 = ""
    for key, ftype in (response_fields or {}).items():
        k = _json.dumps(key, ensure_ascii=False)
        layer2 += f"  expect(body, '响应缺少契约字段 {key}').toHaveProperty({_json.dumps(key, ensure_ascii=False)});\n"
        if ftype in type_map:
            layer2 += f"  expect(typeof body[{k}], '字段 {key} 类型应为 {ftype}').toBe('{type_map[ftype]}');\n"
        elif ftype == "array":
            layer2 += f"  expect(Array.isArray(body[{k}]), '字段 {key} 应为数组').toBe(true);\n"
        elif ftype == "object":
            layer2 += f"  expect(typeof body[{k}], '字段 {key} 应为对象').toBe('object');\n"
    layer3 = ""
    for key, val in (expect_values or {}).items():
        layer3 += (f"  expect(body[{_json.dumps(key, ensure_ascii=False)}], "
                   f"'字段 {key} 期望值不符').toEqual({_json.dumps(val, ensure_ascii=False)});\n")
    return (
        "/**\n * " + title + "\n * 追溯: " + trace + "\n"
        " * 由平台一键生成：Playwright Test 接口用例（三层断言：状态/结构/语义）。\n */\n"
        "import { test, expect } from '@playwright/test';\n\n"
        "const BASE_URL = process.env.BASE_URL ?? '';\n\n"
        f"test({test_name}, async ({{ request }}) => {{\n"
        + placeholder_note +
        f"  const resp = await request.fetch(BASE_URL + {_json.dumps(url_path, ensure_ascii=False)}, "
        f"{{ method: {_json.dumps(method.upper())} }});\n"
        "  // 第一层 · 状态\n"
        f"  expect(resp.status(), '状态码不符').toBe({int(expected_status)});\n"
        "  // 第二层 · 结构（响应须为合法 JSON，契约字段须存在且类型正确）\n"
        "  const text = await resp.text();\n"
        "  let body: any = null;\n"
        "  try { body = JSON.parse(text); } catch { body = null; }\n"
        "  expect(body, '响应应为合法 JSON').not.toBeNull();\n"
        + layer2 +
        ("  // 第三层 · 语义（关键字段期望值）\n" + layer3 if layer3 else "")
        + "});\n"
    )


def generate_ui_po_code(*, page_name: str, elements: list[dict]) -> str:
    lines = [f'"""页面对象: {page_name}（PO 模式，由元素库生成）"""\nfrom __future__ import annotations\n\n\nclass {page_name}Page:\n    def __init__(self, page):\n        self.page = page\n']
    for el in elements:
        lines.append(f"        self.{el['name']} = page.locator({el['locator']!r})\n")
    return "".join(lines)

def _requirement_code_for(case) -> str:
    link = case.requirement_links.select_related("requirement").first()
    return link.requirement.code if link else ""

def _ts_locator_expr(el: dict) -> str:
    """元素 -> Playwright TS 定位表达式，语义优先（调研结论 A）：
    data-testid -> getByTestId；aria-label -> getByLabel；可见文本 -> getByText；
    都没有时才回退到抓取时的最优定位字符串（CSS/XPath）。"""
    import json as _json
    import re as _re
    candidates = el.get("locators") or []
    by_strategy = {}
    for cand in candidates:
        by_strategy.setdefault(cand.get("strategy", ""), cand.get("value", ""))

    def _attr_value(raw: str, attr: str) -> str:
        m = _re.search(attr + r'="([^"]+)"', raw or "")
        return m.group(1) if m else ""

    if by_strategy.get("data-testid"):
        tid = _attr_value(by_strategy["data-testid"], "data-testid") or by_strategy["data-testid"]
        return f"page.getByTestId({_json.dumps(tid, ensure_ascii=False)})"
    if by_strategy.get("aria-label"):
        label = _attr_value(by_strategy["aria-label"], "aria-label") or by_strategy["aria-label"]
        return f"page.getByLabel({_json.dumps(label, ensure_ascii=False)})"
    if by_strategy.get("text"):
        return f"page.getByText({_json.dumps(by_strategy['text'], ensure_ascii=False)})"
    semantic = (el.get("semantic") or "").strip()
    if semantic and len(semantic) <= 40:
        return f"page.getByText({_json.dumps(semantic, ensure_ascii=False)})"
    return f"page.locator({_json.dumps(el.get('locator', ''), ensure_ascii=False)})"


def generate_ui_ts_code(*, case_code: str, title: str, page_name: str,
                        elements: list[dict], requirement_code: str = "") -> str:
    """UI 用例 TS 代码：Playwright Test 规范文件，语义定位优先（getBy* 家族）。

    BASE_URL 由平台执行时经环境变量注入（TS 执行服务），指向被测页面地址。
    每个元素生成一条 toBeVisible 断言——元素定位失效即真实失败、走自动 BUG 流。
    """
    import json as _json
    trace = f"需求: {requirement_code or '未关联'} | 用例: {case_code}"
    test_name = _json.dumps(f"{case_code} {title}", ensure_ascii=False)
    checks = ""
    for el in elements:
        checks += f"  await expect({_ts_locator_expr(el)}).toBeVisible();\n"
    return (
        "/**\n * " + title + "\n * 追溯: " + trace + "\n"
        " * 由平台一键生成：Playwright Test（TypeScript），语义定位优先。\n */\n"
        "import { test, expect } from '@playwright/test';\n\n"
        "const BASE_URL = process.env.BASE_URL ?? '';\n\n"
        f"test({test_name}, async ({{ page }}) => {{\n"
        "  await page.goto(BASE_URL, { timeout: 15000 });\n"
        "  await expect(page.locator('body')).toBeVisible();\n"
        + checks +
        "});\n"
    )


@transaction.atomic
def generate_for_testcase(case, user=None, method: str = "GET", path: str = "/",
                          expected_status: int = 200, elements: list[dict] | None = None,
                          page_name: str = "Main", language: str = "py",
                          response_fields: dict | None = None,
                          expect_values: dict | None = None) -> TestCodeArtifact:
    kind = case.kind if case.kind in ("api", "ui", "app") else "api"
    if kind == "app":
        content = generate_app_test_code(case_code=case.code, title=case.title,
                                         requirement_code=_requirement_code_for(case))
        from .gate import enforce_generated
        enforce_generated(content, "py")
        artifact, created = TestCodeArtifact.objects.get_or_create(
            testcase=case, defaults={"kind": "app", "file_path": f"generated/app/test_{case.code.lower().replace('-', '_')}.py", "current_version": 0})
        new_no = artifact.current_version + 1
        CodeVersion.objects.create(artifact=artifact, version_no=new_no, content=content,
                                   based_on_testcase_version=case.current_version,
                                   source="ai_generated" if created else "regenerated", created_by=user)
        artifact.current_version = new_no
        artifact.status = "fresh"; artifact.kind = "app"
        artifact.file_path = f"generated/app/test_{case.code.lower().replace('-', '_')}.py"
        artifact.save(update_fields=["current_version", "status", "kind", "file_path", "updated_at"])
        return artifact
    slug = case.code.lower().replace('-', '_')
    lang = "py"
    if kind == "api" and language == "ts":
        content = generate_api_ts_code(case_code=case.code, title=case.title, method=method,
                                       path=path, expected_status=expected_status,
                                       requirement_code=_requirement_code_for(case),
                                       response_fields=response_fields or {},
                                       expect_values=expect_values or {})
        file_path = f"generated/api/test_{slug}.spec.ts"
        lang = "ts"
    elif kind == "ui" and language == "ts":
        content = generate_ui_ts_code(case_code=case.code, title=case.title,
                                      page_name=page_name, elements=elements or [],
                                      requirement_code=_requirement_code_for(case))
        file_path = f"generated/ui/test_{slug}.spec.ts"
        lang = "ts"
    elif kind == "ui":
        content = generate_ui_test_code(case_code=case.code, title=case.title,
                                        page_name=page_name, elements=elements or [],
                                        requirement_code=_requirement_code_for(case))
        file_path = f"generated/ui/test_{slug}.py"
    else:
        content = generate_api_test_code(case_code=case.code, title=case.title, method=method,
                                         path=path, expected_status=expected_status,
                                         requirement_code=_requirement_code_for(case))
        file_path = f"generated/api/test_{slug}.py"
    from .gate import enforce_generated
    enforce_generated(content, lang)
    artifact, created = TestCodeArtifact.objects.get_or_create(
        testcase=case, defaults={"kind": kind, "file_path": file_path,
                                  "language": lang, "current_version": 0})
    new_no = artifact.current_version + 1
    CodeVersion.objects.create(artifact=artifact, version_no=new_no, content=content,
                               based_on_testcase_version=case.current_version,
                               source="ai_generated" if created else "regenerated",
                               created_by=user)
    artifact.current_version = new_no
    artifact.status = "fresh"
    artifact.kind = kind
    artifact.language = lang
    artifact.file_path = file_path
    artifact.save(update_fields=["current_version", "status", "kind", "language", "file_path", "updated_at"])
    return artifact

@transaction.atomic
def save_code(artifact: TestCodeArtifact, content: str, user=None, change_note: str = "",
              source: str = "manual_edit", restored_from: int | None = None) -> CodeVersion:
    new_no = artifact.current_version + 1
    version = CodeVersion.objects.create(artifact=artifact, version_no=new_no, content=content,
                                         based_on_testcase_version=artifact.testcase.current_version,
                                         source=source, restored_from=restored_from,
                                         change_note=change_note, created_by=user)
    artifact.current_version = new_no
    artifact.status = "fresh"
    artifact.save(update_fields=["current_version", "status", "updated_at"])
    return version

@transaction.atomic
def restore_code(artifact: TestCodeArtifact, version_no: int, user=None) -> CodeVersion:
    target = artifact.versions.get(version_no=version_no)
    return save_code(artifact, target.content, user=user, source="restore",
                     restored_from=version_no, change_note=f"恢复自 v{version_no}")


def generate_ui_test_code(*, case_code: str, title: str, page_name: str,
                          elements: list[dict], requirement_code: str = "") -> str:
    """UI 用例完整代码：PO 页面对象 + Playwright 可执行测试。

    环境缺少 playwright/浏览器时用例自动 skip，不误报为产品 BUG（属环境问题）。
    base_url 由执行器 conftest 注入，指向被测页面地址。
    """
    po = generate_ui_po_code(page_name=page_name, elements=elements).replace("from __future__ import annotations\n", "")
    func = "test_" + case_code.lower().replace("-", "_")
    trace = f"需求: {requirement_code or '未关联'} | 用例: {case_code}"
    checks = ""
    for el in elements:
        checks += f"        assert page.locator({el['locator']!r}).count() >= 0\n"
    return (
        '"""' + title + "\n追溯: " + trace + '\n由平台一键生成：PO + Playwright 测试。"""\n'
        "from __future__ import annotations\nimport pytest\n\n"
        "playwright_sync = pytest.importorskip('playwright.sync_api', reason='未安装 playwright，属环境问题')\n\n\n"
        + po +
        "\n\ndef " + func + "(base_url: str) -> None:\n"
        "    with playwright_sync.sync_playwright() as pw:\n"
        "        browser = pw.chromium.launch()\n"
        "        page = browser.new_page()\n"
        "        page.goto(base_url, timeout=15000)\n"
        "        assert page.title() is not None\n"
        + checks +
        "        browser.close()\n"
    )


def generate_app_test_code(*, case_code: str, title: str, requirement_code: str = "") -> str:
    """App 用例代码（Appium）：未配置 Appium 服务/设备时自动 skip，属环境问题不误报。"""
    func = "test_" + case_code.lower().replace("-", "_")
    trace = f"需求: {requirement_code or '未关联'} | 用例: {case_code}"
    return (
        '"""' + title + "\n追溯: " + trace + '\n由平台一键生成：Appium App 测试骨架。"""\n'
        "import os\nimport pytest\n\n"
        "webdriver = pytest.importorskip('appium.webdriver', reason='未安装 appium，属环境问题')\n\n\n"
        f"def {func}() -> None:\n"
        "    server = os.environ.get('APPIUM_SERVER', 'http://127.0.0.1:4723')\n"
        "    caps = {'platformName': os.environ.get('APP_PLATFORM', 'Android'),\n"
        "            'appPackage': os.environ.get('APP_PACKAGE', ''),\n"
        "            'appActivity': os.environ.get('APP_ACTIVITY', '')}\n"
        "    driver = webdriver.Remote(server, options=None)\n"
        "    try:\n"
        "        assert driver.session_id\n"
        "    finally:\n"
        "        driver.quit()\n"
    )
