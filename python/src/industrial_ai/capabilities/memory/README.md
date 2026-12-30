# WP-047 记忆生命周期

STEP-093 在独立开发分支交付。前置 STEP-026、032、036、074 及正式装配待主线核对。确认记忆不授予事实确认权。此包不启动模型、向量化或投影消费。

## 接入

- 使用 `MemoryService(engine, access, policy)`，其中 `access` 为对应 PG 的 M01 已认证请求，必须选定项目。为每个请求分别建立实例，禁止共享调用者权限。将取令牌及追踪号的工厂传给 `industrial_ai.interfaces.memory.memory_router(factory)`。
- 必须注入 `MemoryPolicy(conn, access, scope, operation, field_id, value) -> bool`。在传入事务按智能体固定发布、用途、会话及期限、主体、委派范围和真实操作身份复核。核实语义字段、来源对象、内容摘要、数据分级、可记忆性和保留规则，拒绝未授权客户数据、凭据、调试及未确认补丁。列表先核对范围，逐项核对内容。停用、删除、拒绝及撤回允许持权人在不取回已撤销原文时处理。策略无权提交事务或代替 M09 调用模型。
- 内部受信进程可用 `Proposal.from_source(source, scope, field_id, requested_until)` 从已登记的结构化事实字段、明示偏好或经验提取候选，再调用 `service.extract(proposal, key)`。内容和来源均需提供受控 UUID 和 SHA-256。有效期不超过来源保留期限，绝对时间须含时区。项目、会话、偏好和长期经验默认按用户、智能体、项目和用途私有隔离。

## HTTP

所有写请求携带唯一 `Idempotency-Key`。首次候选对应主记录版本 0。同键不同操作或内容返回冲突。同一请求重放返回原始标识回执，读取内容需再次授权。

| 请求 | 参数和行为 |
| --- | --- |
| `GET /api/v1/memory-candidates` | `agent_id`、`purpose`、`kind`，仅 session 必填 `session_id`。可选排他 `cursor`，每页默认 20 条，最多 50 条。返回待审项、当前版本及冲突提示。 |
| `POST /api/v1/memory-candidates/{candidate_id}/decisions` | `expected_revision` 和 `action`。confirm 采纳首条无冲突候选，merge 将选中值写为新版本并保留历史，reject 拒绝，withdraw 撤回。竞争候选须分别处理。 |
| `GET /api/v1/memories` | 与候选列表使用相同范围。仅交付已授权、未失效的当前活动版本。 |
| `PATCH /api/v1/memories/{memory_id}` | `expected_revision` 和 `action`。correct 提供新 `value` 引用及来源，disable 不带值。 |
| `DELETE /api/v1/memories/{memory_id}` | 查询参数 `expected_revision`，不发送正文。递增版本并写墓碑，阻止旧候选生效。 |

PG 同事务保存版本、命令、审计及 Outbox。投递目标 `memory`，事件号为命令 UUID，操作为 `memory.active`、`memory.disabled`、`memory.deleted`。载荷摘要按公共 Outbox 对 `memory_id` 字符串、整数 `revision`、`state` 和 `hash` 计算。STEP-095 需消费事件并按主库现版、有效期、权限和墓碑核对后再投影、召回或删除。

## 选型与验证

2026-12-30 查阅 [langgraph-checkpoint-postgres 3.3.1 发布](https://github.com/langchain-ai/langgraph/releases/tag/checkpointpostgres%3D%3D3.3.1)、[包声明](https://github.com/langchain-ai/langgraph/blob/main/libs/checkpoint-postgres/pyproject.toml)、[PG 存储源码](https://github.com/langchain-ai/langgraph/blob/main/libs/checkpoint-postgres/langgraph/store/postgres/base.py)与[存储用例](https://github.com/langchain-ai/langgraph/blob/main/libs/checkpoint-postgres/tests/test_store.py)。该包声明 MIT，Python >=3.11，通用命名空间和 TTL 适合键值存储。项目要求候选审查、保留期限不可随读延长、版本授权和事务投递，沿用已锁定的 Pydantic、SQLAlchemy、psycopg、M01 和 Outbox。不安装候选包，不引入第二套任务检查点。

`tests/unit/test_wp047_memory.py` 覆盖隔离键、来源字段、失效时间、冲突和接口边界。`tests/integration/test_wp047_memory.py` 依赖已迁移的专用 PG，覆盖并发幂等、撤权、投影事件与删除。执行及证据由主智能体统一记录。真实模型、客户数据、跨智能体共享和向量召回未在此包验收。
