# S03 任务运行与检查点工程报告（2026-12-29）

V3.0 WP-020，STEP-039、040，代码 6e3139e。前置 STEP-018、020、026、030 和 036 均已工程通过，见 [S01/S02 复验](../20261229-s02-a4fd64b/report.md)与台账。M05 依赖的[注册、授权和固定发布](../20261229-s03-36442f3/report.md)已在本轮再次实测。

## 实现范围

R-020 涉及 src/industrial_ai/runtime/task_engine/{contracts,service}.py、runtime/agent_registry/service.py、infrastructure/{persistence/models,persistence/uow,outbox}.py、interfaces/{http,agents,tasks}.py、bootstrap/{app,agents}.py 和 migrations/versions/0008_task_checkpoint.py。TaskService.create 由上游服务提交固定发布、用途、输入引用及摘要和截止时间。注册表在创建事务中按当前身份复核。写入运行、首步、事件、检查点和 Outbox，提交后由独立的投递器送往队列。新运行不能通过旧 CAS 单独更新。八个任务查询和控制接口共用受信身份与错误处理。未开放绕过智能体运行入口的直接创建接口。

## 测试记录

Windows，Python 3.14.5，专用 PostgreSQL 16.14、Redis 5.0.14.1，虚构租户与本地签名。全量测试库升级至 0008，独立库验证两次回退和再升级、旧数据保留。无生产镜像。[实际命令、退出码、版本摘要、节点、失败记录和质量报告](results.json)的 SHA256 为 545edca1e012e94e2081dee211ce84c88aedeff413c7638d1e94eebb7a929122。命令以仓库根目录为基准，原始日志在本机 deliverables/wp010-019-1229。下列各轨复测退出码均为 0。

|用例|测试与断言|结果|
|---|---|---|
|TC-020-POS|OFFLINE，test_wp020_states、test_wp020_contracts、test_wp020_http，合法状态、检查点摘要、控制契约、八项 OpenAPI 操作|PASS|
|TC-020-NEG|OFFLINE，test_wp020_states 独立枚举 Run、Step、Attempt 共 337 个状态对，检查 56 个允许、281 个拒绝，另测跨枚举、终态和非法输入。HTTP 身份、幂等和格式拦截见 test_wp020_http|PASS|
|TC-020-INTEGRATION-1|INTEGRATION，test_wp020_schema 五例，test_wp020_tasks 九例。并发创建与 CAS、回执重放、按版本控制、终态不可复活、关联重试、追踪号、四种事务写失败完整回滚、真实授权、同事务固定发布、HTTP 查询和控制|PASS|

首次收集时服务待开发。DEF-011 的测试夹具先漏填事件运行标识，再误读追踪号，修正后复测通过。因共享授权入口、迁移及投递接口变化，复跑前置与注册表用例。1216 项离线组和 171 项 PG 组全部通过，零跳过。Ruff、格式、mypy 78 个文件、中文注释、架构、密钥、证据、静态自检、离线构建、锁、92 个包的 SBOM 与许可证检查通过。行覆盖率 93.78%，分支 85.84%。原状态机门禁单独统计 uow.py，分支覆盖率 50%，与本次状态对枚举测试统计范围不同。授权、预算、对账及联合发布分支低于 90% 建议值。在线漏洞库、远程 CI 未运行。

## 结论与限制

WP-020 工程通过。下一项 WP-021 负责工作进程领取、租约、栅栏、未知副作用对账及恢复。当前排队不代表已执行，执行中取消记录为 cancel_requested。重试响应预留的 events_url 尚待 WP-023 实现 SSE。未提供 IN01、IN02，不调用真实外部模型或身份服务。正式验收、真实审批、数据外发、试点和生产部署均未执行。
