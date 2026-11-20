# 探索式/生成式测试（阶段 3+）

## 目标
不靠人写用例，从接口契约派生**变异/边界/必填缺失/pairwise 组合**，向真实服务发请求，主动撞出校验缺失与 5xx。

## 实现
- `apps/testcases/exploratory.py`
  - `plan_for_api()`：从 `DiscoveredApi.request_params`（query/body/required/type/example）生成场景：
    - 基线（合法请求）；
    - 单字段变异：空串/超长/特殊字符/脚本/错类型/负数/超大/空值/非法邮箱/手机号/URL；
    - 必填缺失（query/body）；
    - pairwise（最多 4 字段，复用 `combos.pairwise`）；
    - 路径参数用契约示例或默认 `1` 填充并显式提示。
  - `plan_for_case()`：用例 `test_data.request` 存在时同样可做变异。
  - `execute_plan()`：`requests` 并发（4 线程）执行；分类 `ok/rejected/accepted/crash/timeout/error`；
    - **crash**（5xx）、**timeout/error** → 建 BUG（标题去重）；
    - **accepted**（非法输入被 2xx 接受）→ 记为可疑，不自动建单（避免噪音）；
  - 安全：目标必须在项目白名单/本机/内网；场景上限 120；无 base_url 不执行。
- 模型 `ExploratoryRun`：目标、策略、场景数、分布、逐条结果、耗时，可回查。
- 接口：
  - `POST /api/projects/<id>/exploratory/plan` → 预览场景
  - `POST /api/projects/<id>/exploratory/run` → 执行 + 建单
  - `GET  /api/projects/<id>/exploratory/run` → 历史运行
  - `GET  /api/exploratory-runs/<id>` → 单次详情
- 前端：用例详情「探索式测试」面板：选接口/策略、预览、执行，展示分布与命中。

## 验证
- 7 条测试：场景生成（边界/缺失/pairwise）、仅边界策略、无 request 用例报错、预览接口、真实执行 5xx 建单、白名单 403、历史列表。
- 真实联调：对 bili-music `GET /__health` 执行基线 200，1 场景 2ms。

## 老博/老巴对抗视角
| 质疑 | 处理 |
|---|---|
| "乱发请求会不会打坏环境？" | 白名单 + 场景上限 + 超时；默认只做只读 GET 的变异，写接口需用户显式选目标 |
| "5xx 都建单会不会噪音？" | 只对 crash/timeout/error 建单，accepted 只提示；标题指纹去重 |
| "随机测试没有 oracle，怎么判？" | 明确三类可判信号：崩溃、超时、非法输入被接受；其余只记录 |
| "和 Schemathesis fuzz 重复？" | 互补：fuzz 依赖 OpenAPI 原文；探索式用已发现契约，无需完整 spec |

## 边界
- 不做 UI 层猴子点击（需要浏览器/Appium 元素库；当前是接口层探索）。
- pairwise 只取前 4 个字段，避免组合爆炸。
- 写接口（POST/PUT/DELETE）变异会真实改数据，建议只在测试环境执行。
