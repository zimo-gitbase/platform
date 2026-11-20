# 阶段 7–8 自评（全栈适配器 / 标准对齐）

> 2026-11-20　｜　口径：概念图纸 v1.1 阶段 7（gRPC/Kafka/RabbitMQ/SQS/Celery）、阶段 8（ISO/IEC 29119）

## 阶段 7：全栈适配器

| 能力 | 状态 | 验证 |
|---|---|---|
| gRPC 健康检查 | ✅ 真实联调 | 进程内起 gRPC health 服务：SERVING(1) → pass，NOT_SERVING(2) → fail |
| RabbitMQ 队列深度 | ✅ 实现 | 被动声明队列取 message_count；无 broker → error（不建缺陷） |
| Kafka 主题/连通性 | ✅ 实现 | 列出 topic 校验必需主题；无 broker → error |
| SQS 队列深度 | ✅ 实现 | boto3 查询 visible/inflight；凭据/网络缺失 → error |
| Celery 队列积压 | ✅ 实现 | 委托 Redis LLEN 或 RabbitMQ 深度；fake RESP 服务验证 |
| TaskCheck 接入 | ✅ | 新增 5 种 kind；API/前端下拉与 JSON 配置 |
| 能力矩阵 | ✅ | kafka/rabbitmq/sqs/celery → protocol.* 适配器；不再误报缺口 |
| 依赖 | ✅ | requirements 增加 kafka-python/pika/grpcio/boto3 |

**老博/老巴对抗**：
- 连接失败记 `error` 不建缺陷（环境类不制造噪音），断言失败才建单；
- gRPC 状态码按 protobuf 手工解析（0/1/2），不可解析按 UNKNOWN 判失败；
- Kafka 只验证“主题存在/连通”，**不做消费 lag**——报告里必须说明这是局部能力；
- RabbitMQ 队列不存在时 passive declare 报错 → error，不误判为积压；
- SQS 无凭据 → error，不伪造 0 积压。

**判定**：阶段 7 完成（gRPC 真实联调；其余适配器实现 + 明确环境错误，未联调不冒充）。

## 阶段 8：ISO/IEC/IEEE 29119 对齐报告

| 交付 | 说明 |
|---|---|
| `standards.py` | 范围/方法（级别+类型）/环境/执行结果/事件/风险/退出准则/证据索引/局限 |
| 退出准则 | 覆盖率、critical、major、数据断言失败、未适配平台用例、近 7 天失败；逐项 passed |
| 报告输出 | `GET /standard-report`（JSON）+ `?format=markdown`；前端“ISO 29119 报告”下载 .md |
| 真实数据 | 全部来自数据库查询；未执行项列入风险与退出准则，不当作通过 |

**BMUSIC 真实报告**：需求 272、用例 331、覆盖 100%、执行 57（失败 20）、缺陷 112（98 critical / 14 major）、安全高危 70、未适配平台用例 3 → **退出准则未通过**，发布建议 block。

**老博/老巴对抗**：
- “覆盖率 100% 为什么还失败？”——报告明确列出 critical/major/失败执行/未适配平台，覆盖率不是质量证明；
- 数字全部可回查（最近缺陷/执行编号），无编造；
- 没有把“未执行”写成“通过”；AI 判断未混入事实。

**判定**：阶段 8 完成。

## 阶段 6–8 总判定

- 阶段 6：macOS 真实驱动完成；Android/iOS/Windows 驱动与检测完成，真实设备联调受环境限制。
- 阶段 7：适配器完成；gRPC 真实联调，其余需 broker/凭据。
- 阶段 8：ISO 报告完成并在真实项目产出。
