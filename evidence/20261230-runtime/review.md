# S03 运行前置工程复核

2026-12-30，基线 f468f8b，M05、M06、M09 修复 311e21f 和 870354a。未修改 0007–0010 迁移和依赖。这里登记验证范围，正式状态以执行台账及最终组合提交的复测为准。WP-019、020 等待 STEP-036，WP-021 等待 STEP-040，WP-022、023 继续按图恢复。

## 改动与问题

- DEF-069。智能体对象 ACL 仍有效时，撤销项目权限后仍可能访问修订或重放旧命令。runtime/agent_registry/service.py 将项目权限检查放在定义锁之前，查询列表过滤无项目权限的记录，返回完整定义须同时具有读取和执行权。新增 test_project_revocation_blocks_agent_objects_and_command_replay。
- DEF-070。外部动作在途撤权时，完成逻辑原先只检查键和输出。runtime/task_engine/effects.py 从意图记录复算原始动作键，worker.py 在同一事务核验原意图授权，不重做预算预占。新增 test_commit_requires_original_intent 和 test_revoked_intent_cannot_commit_or_restart。
- DEF-071。任务创建幂等重放跳过登记所需预算和会话检查。runtime/task_engine/service.py 在命令锁内委托 runtime/agent_runtime/journal.py 核实同一运行、预算、会话和固定登记。损坏的回执必须转恢复处理。新增 test_registration_replay_requires_live_scope 和 test_malformed_task_receipt_never_grants_replay。

## Case 与实际检查点

下表均位于 python/tests，文件名省略 .py。OFFLINE 只覆盖可执行的本地合同和控制逻辑。真实进程、数据库、Redis、并发和撤权断流须另看相应轨结果。

|用例|对应测试|检查范围|
|---|---|---|
|TC-019-POS、TC-019-NEG|unit/test_wp019_models、contract/test_wp019_http、security/test_wp019_models_security|定义、修订、策略、用途、非规范 schema、认证及脱敏|
|M05-FUNC|contract/test_wp019_models_contract、integration/test_wp019_registry|所有依赖类别、配置与注册策略、别名和固定发布、搜索、注销及历史|
|M05-EDGE、TC-019-INTEGRATION-1|integration/test_wp019_registry、test_wp019_schema|双智能体并行、项目及对象撤权、发布错配、同名冲突、CAS、租户外键、审计回滚|
|TC-020-POS、TC-020-NEG|unit/test_wp020_states、contract/test_wp020_contracts、test_wp020_http|运行、步骤、尝试状态矩阵及终态，检查点、幂等键、禁止客户端任意转换|
|TC-020-INTEGRATION-1|integration/test_wp020_tasks、test_wp020_schema|并发创建、CAS、trace、同事务投递、回滚、追加检查点、损坏回执|
|TC-021-POS、TC-021-NEG|unit/test_wp021_leases、security/test_wp021_security|恢复矩阵、租期边界、参数和稳定动作键、租约凭据|
|TC-021-RECOVERY-1、X-FENCE-LATE|integration/test_wp021_recovery、test_wp021_worker、test_wp023_m09_protocol|真实子进程退出、独占 PG 连接断开、Redis 重投、晚到栅栏、并发取消|
|X-EFFECT-UNKNOWN|integration/test_wp021_effects、test_wp021_worker|动作超时、取消、撤权、过期恢复、未知状态与重投阻断|
|TC-022-POS、TC-022-NEG、TC-022-CONTRACT-1|contract/test_wp022_contracts、test_wp022_execution、unit/test_wp022_schema、integration/test_wp022_journal|三种运行上下文、双智能体与会话、策略与能力边界、超时、取消、参数、预算授权重放|
|TC-023-POS、TC-023-NEG|unit/test_wp023_human_policy、test_wp023_sse_cursor、contract/test_wp023_human_http、test_wp023_sse_http|游标、权限、主体、nonce、过期边界和禁止自报签核|
|TC-023-INTEGRATION-1|integration/test_wp023_human_decisions、test_wp023_sse_pg|抢占、相反决定、取消、回滚、断流重连、滞后游标和快照|
|TC-023-SECURITY-2、X-SSE-REVOKE|security/test_wp023_human_scope、integration/test_wp023_human_scope_pg、test_wp023_sse_revocation|跨主体、旧摘要和历史权限、空闲期撤权、旧游标重连与待办脱敏|
|M09-FUNC、M09-EDGE|integration/test_wp023_m09_protocol、test_wp021_recovery、test_wp020_tasks|事务 ID、投递、检查点、租约、未知回执、真实并发取消和事件序号|
|TC-024-POS、TC-024-NEG、M06-FUNC、M06-EDGE、B12-E2E|contract/test_wp024_http、test_wp022_execution、integration/test_wp024_agent_runs、test_wp024_journal_retry|仅独立 API、协议、ASGI、真实 PG 和模拟授权服务，未补正式容器和外部验证|
|TC-024-E2E-1、TC-024-MODEL-2|未运行|前者明确要求容器，后者须 IN02 授权，均保持阻塞|

## 证据与范围

执行人 Codex 运行链。Windows、Python 3.14.5、项目虚拟环境，PYTHONPATH 指向本工作树 python/src。人工构造虚构输入，未连接真实客户或调用付费模型。项目 D-005 和历史 evidence/20261229-s03-2f1e869/report.md 采用本地真实独占 PG、Redis 和隔离子进程验证。STEP-038、040、042、044、046 的 Case 未指定额外容器场景。STEP-048 的真实容器演练不能由这些结果替代。

- 311e21f 首轮离线 436 通过，mypy 检出 RowMapping 注解不匹配。原始记录在本工作树 deliverables/20261230-runtime/20261230-210935-391。主控在仓库 deliverables/python-recovery/runtime/20261230-210927-490 以真实 PG 和 Redis 验证 122 项通过。这个结果尚未覆盖 870354a 的三个损坏回执反例。
- 870354a 复验的[命令、退出码和日志摘要](results.json)对应本树 deliverables/20261230-runtime/20261230-211056-822。离线 436 通过，包括 WP-019 至 WP-024 的 85、98、64、105、48、36 项。Ruff、格式、中文注释、架构和 mypy 176 个源文件通过。保留 Starlette 测试客户端的弃用警告。真实集成、完整前置及后继资格由主控在合并后集中复验。
- 本轮核对 [SQLAlchemy 发布记录](https://github.com/sqlalchemy/sqlalchemy/releases)、[2.0.44 事务实现](https://github.com/sqlalchemy/sqlalchemy/blob/rel_2_0_44/lib/sqlalchemy/engine/base.py)与[事务测试](https://github.com/sqlalchemy/sqlalchemy/blob/rel_2_0_44/test/engine/test_transaction.py)。沿用已锁定的 SQLAlchemy 2.1.10 及 PgAccess 行锁，使用同一连接复核权限。框架本身无法代替项目的回执身份和 M09 状态判定。
