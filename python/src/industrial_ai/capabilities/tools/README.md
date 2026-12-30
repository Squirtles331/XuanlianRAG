# STEP-099 工具登记与风险准入

本分支提供工具定义、修订、发布绑定、撤销和受控调用前的核验。真实调用、超时、对账以及业务连接器的网络操作留给 STEP-101。M09 保管动作状态和调用回执，`EffectReceipt` 只描述已有回执的引用。

## 装配方式

- 从批准的部署配置生成 `Connector`，按连接器编号、固定版本和操作唯一登记。执行器键、执行器版本与目标摘要必须和实际部署一致。外部目标只允许低分级只读操作，候选写只能进入受控的本地候选存储。HTTP 不提供动态注册执行器、配置网络目标或提交工具调用的入口。
- 用 `ToolCatalog(entries, checked_schema=checked_schema, validate_payload=validate_payload)` 注入 M06 现有结构及实例校验器。输入对象须显式声明 `additionalProperties: false`。基础版字符串参数仅接受长度 1 至 128 的业务标识、编号或日期，支持中文、数字、下划线及非首位连字符。文本内容使用受控对象引用，适配器不得将字符串插入 URL、脚本或 SQL。
- 每个请求重新装配 `ToolRegistry(engine, access, catalog, releases=GovernedReleases(engine, access), authorize_call=guard)`，并通过 `interfaces.tools.tools_router(factory)` 提供路由。工厂仅接收凭据和服务端生成的追踪标识。PG 增量迁移仅在本支独立使用，集成前由主线协调迁移链。
- HTTP 与运行时授权共用 M01 项目、工具和连接器的 ACL。项目版本为 1，定义版本为 `row_version`，连接器版本为 `connector_version`。创建定义不会自动授予访问权限。绑定与撤销要求项目和工具的管理员权限。发布前后都复核 M04 的相同租户、具体版本、清单摘要和审批有效期。
- `guard(conn, access, call, connector, release)` 必须在当前短事务独立核实 M09 效果键、调用参数摘要、工作权、固定发布、用途、委派交集、预算及所涉对象的分级和授权。候选写须复核业务审批，出站须复核实际目标摘要、连接器版本和逐对象外发批准。只能明确返回真值或抛出脱敏领域错误。缺失时 `admit` 拒绝调用。准入结果不具备离线执行效力，实际发起前须复查并核对 `arguments_digest`，输出继续通过 `check_output` 和对象级授权。
- 已经发布的版本通过 M04 暂停或恢复。M20 的 `revoke` 是不可逆的本地禁止调用。集成时在 M17 获取 M04 的实时直接依赖后，须在同一短事务逐条调用 `require_description(conn, manifest)`，撤权后即阻止参数描述进入上下文。后续每次发送前沿用相同检查。

## 接口

所有请求使用 Bearer 身份，POST 须提供 `Idempotency-Key`。写命令在同一 PG 事务中串行化相同键，保存请求摘要和回执。校验是只读操作，重复请求按当前权限重新读取。

| 路径 | 语义 |
| --- | --- |
| GET /api/v1/tools | 当前项目授权过滤，使用 cursor 及 limit，每页至多 50 项 |
| POST /api/v1/tools | 用 tool_key 创建租户内唯一的空定义 |
| POST /api/v1/tools/{tool_id}/revisions | 提交 expected_revision 和受审的 spec，追加未发布版本 |
| POST /api/v1/tools/{tool_id}/validate | 提交 version 生成无审批的 M04 清单模板，明确携带 classification、input_schema 和修订摘要 |
| POST /api/v1/tools/{tool_id}/releases | 提交 version、expected_revision 及有效 manifest_id 绑定已发布版本 |
| POST /api/v1/tools/{tool_id}/revoke | 提交 version、expected_revision 永久撤销本地修订 |

## 开源取舍和验证记录

2026-12-30 查阅 [MCP Python SDK 发布](https://github.com/modelcontextprotocol/python-sdk/releases)、[v1.26.0 ToolManager](https://github.com/modelcontextprotocol/python-sdk/blob/v1.26.0/src/mcp/server/fastmcp/tools/tool_manager.py) 及[工具服务用例](https://github.com/modelcontextprotocol/python-sdk/blob/v1.26.0/tests/server/fastmcp/test_server.py)。[mcp v2.4.1](https://github.com/modelcontextprotocol/python-sdk/blob/v2.4.1/pyproject.toml) 声明 MIT，要求 Python 3.11 及以上。参考按名称登记、未知工具拒绝的思路。当前无需协议传输或动态执行，目录本身无法替代本项目的精确版本、权限、事务和 M09 动作权威。沿用已锁定的 Pydantic、SQLAlchemy、FastAPI 和标准库，未引入新依赖。

离线行为及安全反例位于 `tests/unit/test_wp050_tools.py`。专用 PG 的 ACL、幂等、审批绑定与撤权用例位于 `tests/integration/test_wp050_tools.py`。本分支开发者未自行执行测试，集中运行结果以主线实际证据为准。正式集成等 STEP-026、028、036、042 的工程前置恢复。
