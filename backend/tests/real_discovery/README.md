# 从空需求库验收：真实产品，而不是测试库条数

这里验证**需求挖掘器**，被测对象是另一个完整、可交互的产品：回退版测试平台 `5b1156a5ba36269860fb74efc4876b89cb2560ec`。两者运行在不同进程和临时 SQLite 中。下面的办法不会连接已有平台，不读取账号密钥，不调用在线模型，不申请入库/归档，也不触发浏览器下载。

## 三份互不混用的输入

1. **给挖掘器**：从指定版本源码包提取应用源码（后端应用和配置、前端及 runner 源码和包描述），以及真实运行的测试管理页面。不给历史需求、产品说明书、README、独立测试、夹具或评分表。仅创建一个空项目供导航。应用代码内的注释仍保留，不能因此当成已实现功能。
2. **让用户入口执行**：Chromium 打开构建后的产品；在挖掘平台点「测试管理 → 需求 → 双源挖掘 PRD」，**从页面新增仓库、填写运行地址、点开始**。同时验证开始前、完成后，两个项目需求数都是 0。记录完整任务响应与源码和构建指纹；候选生成，不代表任何业务规则已通过。
3. **给验收人**：在另一个全新、一次性启动的回退平台上用真实 HTTP 执行正反例，读回持久化状态。观察数据来自这里，不会成为挖掘时的网络流量或数据库数据。产出和证据一起离线判分。10 个锚点覆盖必填、枚举、拆分、升版、关联影响、覆盖率、评审和模块规范，不是全产品的需求清单。

## 复跑

需 Python ≥3.12、Node/npm、可用 Chromium。下面在候选版本仓库根目录执行。目标包 SHA-256 必须与脚本中固定的 `0795a0c…746f` 相符；为防止混入历史数据或答案，不支持把任意现成工作目录直接当输入。

```sh
ROOT=$PWD
LAB=$ROOT/backend/tests/real_discovery
WORK=$(mktemp -d)
TARGET=5b1156a5ba36269860fb74efc4876b89cb2560ec
curl --fail --location --silent --show-error \
  "https://codeload.github.com/zimo-gitbase/platform/tar.gz/$TARGET" -o "$WORK/target.tar.gz"
mkdir "$WORK/product"
tar -xzf "$WORK/target.tar.gz" --strip-components=1 -C "$WORK/product"
(cd "$WORK/product/frontend" && npm ci && npm run build)
(cd frontend && npm ci && npm run build)
(cd runner && npm ci && npm run build)

python3 -m venv "$WORK/venv"
PY=$WORK/venv/bin/python
"$PY" -m pip install -r backend/requirements.txt playwright
# 选择本机 Chromium，确保 Python 与 Node 使用同一可执行文件。
# 若没有，先运行 "$PY" -m playwright install chromium，再取路径。
if [ -z "${PW_CHROMIUM_PATH:-}" ]; then
  export PW_CHROMIUM_PATH=$("$PY" -c 'from playwright.sync_api import sync_playwright; p=sync_playwright().start(); print(p.chromium.executable_path); p.stop()')
fi
"$PY" "$LAB/live.py" --target-archive "$WORK/target.tar.gz" \
  --target-dist "$WORK/product/frontend/dist" --out "$WORK/result" \
  --candidate-revision "$(git rev-parse HEAD)"
"$PY" "$LAB/assess.py" --run "$WORK/result" --target-archive "$WORK/target.tar.gz" --gate
```

不需要模型权限。浏览器依赖要预装；`PW_CHROMIUM_PATH` 必须是可启动的二进制。不要传入线上部署、用户数据库、真实 API Key 或有秘密的源码。目标前端须从同一固定包构建，同条件对照时构建指纹应一致。若候选是未提交的集成工作树，请在 `--candidate-revision` 标明 `<基线>+working-tree`；指纹以实际应用源码和构建输出为准。

## 怎样看分数

- `observations.json` 是单独运行的目标实测；`mining-result.json` 是真实 UI 触发的完整响应；`provenance.json` 记录冷启动、产物指纹和时间；`assessment.json` 对每条规则列出候选 ID、标题及命中源码行。输出目录独立于目标源码包。
- **有证据命中**：在候选的陈述中找到预先规定的条件和结果，方法不矛盾，且其自身证据指向固定目标中支持该规则的具体代码段。接口名、字段列表、「如何验证？」、同文件另一行、实测 HTTP 200 都不能单独得分。仅有运行流量、同义改写或分散在多段的规则可能需要人工二次核准；自动漏报不等于功能不存在。
- **误报与待核实分开**：检查实际 GET/POST 都有效的地址是否被报告方法冲突；3 个实测 405 的反例是否被标作 2xx；候选是否借用另一操作的网络证据；是否仅凭源码注释报告一个操作。没有同方法、同路径对应事实的状态只记为「无佐证」，不武断认为响应本身不可能。无关草案是未评分，不当作误报。
- **通过门槛**：此固定样本的 10 条中至少 8 条有规则及来源；上述误报与无佐证记录均为 0。仅限这个版本、入口、可见角色、规则模式，不代表总体精确率、召回率或未知行业规则覆盖率。10 项是小而有意挑选的跨模块样本，不能外推。
- 普通 `assess.py` 写报告；加 `--gate` 时质量未达标返回 1。来源/采集损坏、缺少独立观察等是运行失败，不能记为通过。`python "$LAB/test_assessment.py"` 只检查判分器本身，不是挖掘质量证明。
- 完成人工复核时保留候选 ID、实际语句、目标源码/实测证据和判定理由；不要为了及格而改评分规则或针对项目 ID 加生产特例。若业务意图无法从证据恢复，请作为待确认问题。
