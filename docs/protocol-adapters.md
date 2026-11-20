# 协议适配扩展：GraphQL / WebSocket / Kafka 消费积压（2026-11-21）

> 补齐概念图纸 §2.2「接口：REST / GraphQL / gRPC / WebSocket / Webhook」与「消息队列」中 GraphQL、
> WebSocket、Kafka **消费积压（lag）** 三个缺口；三者都能挂到调度器做定时断言，失败建缺陷、环境不可用只记 error。

## 0. 一览

| TaskCheck kind | 入口函数 | 判定通过 | 依赖 |
|---|---|---|---|
| `graphql_query` | `protocols.graphql_query(url, query, variables, expect_json_path, timeout)` | HTTP 2xx + 无业务 errors + 断言路径非空 | `requests`（已有） |
| `ws_check` | `protocols.ws_check(url, send_text, expect_substring, timeout)` | 连上、发出、收到一条且包含期望子串 | `websocket-client==1.9.2` |
| `kafka_lag` | `protocols.kafka_lag(bootstrap, group, max_lag, timeout)` | 总 lag ≤ `max_lag` | `kafka-python==3.0.13` |

三者同时注册在 `apps/executions/protocols.ADAPTERS`，`taskcheck.run_check` 与
`taskcheck.run_due_task_checks` 走同一分支路由，返回结构与既有 gRPC/RabbitMQ/SQS/Celery 适配器一致
（`{passed, error, detail}`），因此调度器、报告页列表、手动运行 API 无需改动即可用。

## 1. GraphQL

### 1.1 调用方式

```
POST <url>
Content-Type: application/json
Accept: application/json

{"query": "...", "variables": {...}}   # variables 为空时省略
```

### 1.2 返回结构

```json
{
  "ok": false,
  "status": 200,
  "errors": ["Cannot query field 'x' on type 'Query' (path=x)"],
  "data_excerpt": null,
  "error": null,
  "expect_json_path": "user.email",
  "path_found": false,
  "message": "GraphQL 业务错误：Cannot query field ..."
}
```

- `data_excerpt`：`data` 的 JSON 截断（800 字），不是整包响应，避免 `last_result` 膨胀。
- `errors`：GraphQL 响应体 `errors[].message`（带 `path`），最多 5 条。
- `error`：**只有传输层问题才非空**（超时、拒连、DNS、非 JSON 响应以外的情况见下）。

### 1.3 判定语义

| 现象 | ok | TaskCheck 状态 | 是否建缺陷 |
|---|---|---|---|
| HTTP 200 + `data` 有值、无 errors | true | pass | 否 |
| HTTP 200 + `errors` 非空（GraphQL 业务错误） | false | **fail** | 是 |
| HTTP 4xx/5xx（服务端明确报错） | false | **fail** | 是 |
| `expect_json_path` 指向的值为 null/空串/空数组/空对象 | false | **fail** | 是 |
| 响应不是 JSON 对象 | false | **fail** | 是 |
| 请求超时 / 连接被拒 / DNS 失败 / 缺 url 或 query | false | **error** | 否 |

`expect_json_path` 用点路径：`user.name`、`items[0].id`、`results.0.title`；数字段按数组下标解析。
断言的是“路径非空”，`false`/`0` 视为非空（是真实业务值）。

### 1.4 配置示例

```json
{"url": "http://127.0.0.1:8000/graphql",
 "query": "query Order($id: ID!) { order(id: $id) { id status } }",
 "variables": {"id": "42"},
 "expect_json_path": "order.status",
 "timeout": 10}
```

## 2. WebSocket

### 2.1 调用方式

```
websocket.create_connection(url, timeout=T) → send(send_text) → recv() 一条 → close()
```

- 只收**一条**消息，不等待后续消息、不处理分片/二进制业务协议（二进制帧按 UTF-8 解码后断言）。
- `send_text` 为字符串时原样发送；为对象时按 JSON 序列化发送；为空则不发。

### 2.2 返回结构

```json
{"ok": true, "matched": true, "received_excerpt": "{\"event\":\"order.created\"}",
 "error": null, "message": "", "url": "ws://127.0.0.1:8765"}
```

### 2.3 判定语义

| 现象 | ok | TaskCheck 状态 | 是否建缺陷 |
|---|---|---|---|
| 连接成功、收到消息且包含 `expect_substring` | true | pass | 否 |
| 收到消息但不包含期望子串 | false | **fail** | 是 |
| `expect_substring` 为空且收到空消息 | false | **fail** | 是 |
| 握手/连接被拒、url 不是 ws:// wss://、缺 websocket-client | false | **error** | 否 |
| 等消息超时（`timeout` 秒） | false | **error** | 否 |
| 连接中途断开/协议错误 | false | **error** | 否 |

### 2.4 配置示例

```json
{"url": "ws://127.0.0.1:8765/ws/orders",
 "send_text": "{\"type\":\"subscribe\",\"topic\":\"orders\"}",
 "expect_substring": "order.created",
 "timeout": 5}
```

## 3. Kafka 消费积压（lag）

### 3.1 算法

```
1. KafkaAdminClient.list_consumer_group_offsets(group)   # 新版客户端命名
   或 list_group_offsets(group)                          # kafka-python 3.0.x 命名
   → {TopicPartition: OffsetAndMetadata(committed)}
2. KafkaConsumer(group_id=None).end_offsets(partitions)  # 各分区当前末尾位点
3. lag(p) = max(0, end(p) - committed(p))；total_lag = Σ lag(p)
4. total_lag ≤ max_lag → pass；否则 fail
```

- 兼容两种 admin 方法名：优先 `list_consumer_group_offsets`，不存在时回退 `list_group_offsets`，
  并把 `{group: {tp: meta}}` 形式自动解包。
- 已提交位点为 `-1` 的分区跳过（无有效位点，无法算 lag）。
- `partitions` 只落前 20 个（按 lag 降序），另给 `partition_count`。

### 3.2 返回结构

```json
{"ok": false, "error": null, "message": "消费组 orders 积压 40 条，超过阈值 10",
 "group": "orders", "bootstrap": "127.0.0.1:9092",
 "total_lag": 40, "max_lag": 10, "partition_count": 2,
 "partitions": [{"topic": "orders", "partition": 0, "committed": 100, "end": 140, "lag": 40},
                {"topic": "orders", "partition": 1, "committed": 5, "end": 5, "lag": 0}]}
```

### 3.3 判定语义

| 现象 | ok | TaskCheck 状态 | 是否建缺陷 |
|---|---|---|---|
| broker 可达、位点可读、total_lag ≤ max_lag | true | pass | 否 |
| total_lag > max_lag | false | **fail** | 是 |
| broker 不可达 / 无权限 / 认证失败 | false | **error** | 否 |
| 消费组无已提交位点（未启动或未提交） | false | **error** | 否 |
| 读 end_offset 失败（broker 中途断开） | false | **error** | 否 |
| 缺 bootstrap 或 group、缺 kafka-python | false | **error** | 否 |

“消费组没有位点”按 **error** 处理而不是 pass：平台无法据此证明“消费正常”，遵守概念图纸
“缺少适配/证据时必须明确报错，不得假装通过”的判定标准。

### 3.4 配置示例

```json
{"bootstrap": "127.0.0.1:9092", "group": "order-consumer", "max_lag": 100, "timeout": 10}
```

`bootstrap` 也接受 `["b1:9092", "b2:9092"]` 列表（逗号拼接进 detail）。

## 4. 挂到 TaskCheck / 调度器

```bash
# 建检查
curl -X POST http://127.0.0.1:8000/api/projects/1/task-checks \
  -H 'Content-Type: application/json' \
  -d '{"name":"GraphQL 订单状态","kind":"graphql_query","interval_minutes":5,
       "config":{"url":"http://127.0.0.1:8000/graphql","query":"{ order { id } }",
                 "expect_json_path":"order.id"}}'

# 手动跑一次
curl -X POST http://127.0.0.1:8000/api/task-checks/1/run
```

- `run_due_task_checks()` 按 `interval_minutes` 到期执行，三个新 kind 与旧 kind 混跑，单项异常不影响其他项。
- 结果写 `last_run_at / last_status / last_result`；页面列表直接展示。
- 新 kind 已加入 `TaskCheck.KIND`（迁移 `projects/0018_taskcheck_protocol_kinds.py`），API 创建时
  未知 kind 仍回退 `sql_absent`。

## 5. error vs fail（与既有约定一致）

| | 含义 | 建缺陷 | 典型场景 |
|---|---|---|---|
| pass | 断言成立 | 否 | 数据非空、消息包含、lag 达标 |
| fail | 被测系统行为不符合预期 | 是（同标题未关闭去重） | GraphQL errors、消息不匹配、lag 超阈值、HTTP 5xx |
| error | 环境/配置问题，不能证明系统好坏 | 否 | 超时、拒连、broker 不可达、依赖缺失、配置缺字段 |

三个函数内部用 `error` 字段表达 error 语义（而不是抛异常），`protocols.run` 统一返回
`{passed, error, detail}`，`taskcheck` 一旦看到非空 `error` 就记 error 且不建单。

## 6. 依赖

```
# backend/requirements.txt / backend/requirements-prod.txt
websocket-client==1.9.2
kafka-python==3.0.13（requirements.txt 原已有，prod 本次补入）
```

`pip install websocket-client`；缺库时 `ws_check` 返回 error（“缺少 websocket-client”），不会 ImportError 崩调度器。

## 7. 未真实联调说明（重要）

本轮**没有真实 broker / 真实 WebSocket 服务 / 真实 GraphQL 服务**，全部用本地假服务与 fake 客户端验证：

| 项 | 验证方式 | 未覆盖 |
|---|---|---|
| GraphQL | 本地 `http.server`：200+data、200+errors、500、慢响应超时、路径为空、非 JSON | 真实认证头、真实 schema 复杂度、真实网关限流 |
| WebSocket | 手写最小 RFC6455 服务（握手/掩码帧/close）：成功、内容不匹配、握手后不回包超时、端口拒绝 | wss/TLS、子协议、压缩扩展、订阅多消息、二进制协议 |
| Kafka lag | monkeypatch `KafkaAdminClient` / `KafkaConsumer` 返回固定位点与 end_offset：正常/超阈/新方法名/构造失败/无位点/end_offsets 失败 | 真实 broker 的 OffsetFetch 行为、ACL/SASL、分区扩缩容、事务消息 |

因此：**积分/断言的数学与分支已被单测覆盖，端到端“连真 Kafka/真 WS 服务”未验证**。接真实环境时
优先核对：Kafka 版本是否支持 `list_consumer_group_offsets`（否则走 `list_group_offsets`）、
消费组是否有活跃消费者（无消费者时 end_offset 不前进，lag 会持续增长）、GraphQL 网关是否要求
`Authorization`（当前函数不收自定义 header）。

## 8. 测试

`backend/tests/test_protocols_extra.py`（22 个用例，不依赖网络/broker）：

```bash
cd backend && DB_ENGINE=sqlite .venv/bin/python manage.py test tests.test_protocols_extra --noinput
```

覆盖：GraphQL 成功/业务错误/HTTP 500/超时/路径为空/缺参 + POST JSON 形状；WebSocket
成功/不匹配/超时/拒连/协议头错误；Kafka lag 计算/阈值/新方法名/不可达/无位点/end_offsets 失败；
TaskCheck 路由（pass/fail/error + 缺陷去重）、`run_due_task_checks` 三类混跑、API 接受新 kind。
