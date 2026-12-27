"""Render reviewed, data-only HTTP and browser checks. User text only enters code as quoted literals."""
import json


def render_check(case_code, check, language):
    if check.get("mode") == "journey":
        if language != "py":
            raise ValueError("探索路径使用 Python + Chromium 执行")
        from apps.flow_lab.exploration.checks import render
        return render(case_code, check)
    if check.get("mode") == "flow":
        if language != "py":
            raise ValueError("隔离流程使用 Python + Chromium 执行")
        from apps.flow_lab.oracle import render
        return render(case_code, check)
    if check.get("mode") == "ui":
        return _render_ui(case_code, check, language)
    path, field = check["path"], check["field"]
    expected, status = check["expected"], int(check["status"])
    if language == "ts":
        literal = lambda value: json.dumps(value, ensure_ascii=True)
        return (
            'import { test, expect } from "@playwright/test";\n\n'
            f'test({literal(case_code)}, async ({{ request, baseURL }}) => {{\n'
            f'  const response = await request.get((baseURL || process.env.BASE_URL || "").replace(/\\/$/, "")'
            f' + {literal(path)}, {{ maxRedirects: 0 }});\n'
            f'  expect(response.status()).toBe({status});\n'
            '  const body = await response.json();\n'
            f'  expect(Object.prototype.hasOwnProperty.call(body, {literal(field)})).toBe(true);\n'
            f'  expect(body[{literal(field)}]).toEqual({literal(expected)});\n'
            '});\n'
        )
    return (
        "import pytest\nimport requests\n\n\n"
        f"def test_{case_code.lower().replace('-', '_')}(base_url):\n"
        f"    response = requests.get(base_url.rstrip('/') + {path!r}, timeout=10, allow_redirects=False)\n"
        f"    assert response.status_code == {status}\n"
        "    body = response.json()\n"
        f"    if not isinstance(body, dict) or {field!r} not in body:\n"
        f"        pytest.fail({'响应缺少字段 ' + field!r})\n"
        f"    actual = body[{field!r}]\n"
        f"    expected = {expected!r}\n"
        "    assert isinstance(actual, bool) == isinstance(expected, bool)\n"
        "    assert actual == expected\n"
    )


def _render_ui(case_code, check, language):
    path, trigger, target = check["path"], check["trigger"], check["target"]
    expected, status = check["expected"], int(check["status"])
    if language == "ts":
        lit = json.dumps
        click = f'  await page.locator({lit(trigger)}).click();\n' if trigger else ""
        return (
            'import { test, expect } from "@playwright/test";\n\n'
            f'test({lit(case_code)}, async ({{ page, baseURL }}) => {{\n'
            f'  const response = await page.goto((baseURL || process.env.BASE_URL || "").replace(/\\/$/, "")'
            f' + {lit(path)});\n'
            f'  expect(response?.status()).toBe({status});\n'
            + click +
            f'  const state = page.locator({lit(target)});\n'
            '  await expect(state).toBeVisible();\n'
            f'  await expect(state).toHaveText({lit(expected)});\n'
            '});\n'
        )
    click = f"            page.locator({trigger!r}).click()\n" if trigger else ""
    return (
        "import os\nimport shutil\nimport pytest\n\n"
        "pw = pytest.importorskip('playwright.sync_api')\n\n\n"
        f"def test_{case_code.lower().replace('-', '_')}(base_url):\n"
        "    with pw.sync_playwright() as engine:\n"
        "        executable = os.environ.get('CHROMIUM_PATH') or shutil.which('chromium')\n"
        "        if not os.path.isfile(executable or engine.chromium.executable_path):\n"
        "            pytest.skip('未安装 Chromium')\n"
        "        browser = engine.chromium.launch(executable_path=executable)\n"
        "        try:\n"
        "            page = browser.new_page()\n"
        "            page.set_default_timeout(10000)\n"
        f"            response = page.goto(base_url.rstrip('/') + {path!r}, wait_until='domcontentloaded')\n"
        f"            assert response is not None and response.status == {status}\n"
        + click +
        f"            state = page.locator({target!r})\n"
        "            pw.expect(state).to_be_visible()\n"
        f"            pw.expect(state).to_have_text({expected!r})\n"
        "        finally:\n"
        "            browser.close()\n"
    )
