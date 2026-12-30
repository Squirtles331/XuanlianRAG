# S03 独立智能体和任务中心纵向验证（2026-12-29）

V3.0，WP-024，STEP-047 已实现、STEP-048 容器验收阻塞。验证代码 2f1e869。前置 STEP-044 与 STEP-046 的执行合同及事件轨见[前置报告](../20261229-s03-c8ec168/report.md)。本次补充 M09 两项合同和历史授权用例的逐项映射，复核受影响的 WP-019 至 WP-023，S03 工程要求中 28/29 通过。未生成生产镜像，不代表 S03 通过或正式准入。

[命令、版本、环境、测试节点与失败摘要](results.json) 的 SHA256 为 7f9d757015317d2740b5e427cbe99a4664f7efed94237609ef7e2d960f16f8fc。Windows、Python 3.14.5、PostgreSQL 16.14、Redis 5.0.14.1，迁移 0010。随机生成的本机虚构租户、受控对象、测试签名和能力合同适配器。模型、业务数据和费用均未真实外发，测试使用回执引用，不推算金额。

## 代码与调用方式

- src/industrial_ai/bootstrap/{app,agents,execution}.py 和 interfaces/agent_runs.py 提供异步提交，运行详情和任务查询在 runtime/agent_runtime/journal.py、runtime/task_engine/{service,worker}.py 与 interfaces/tasks.py。真实客户端需组合根显式绑定凭据解析器、对象访问、范围核验、M02 预算、M03 网关及动作授权。未配置运行工厂时拒绝提交。不会自动使用测试适配器或本地模型。
- `POST /api/v1/agents/{agent_id}/runs` 要求 Bearer 和 Idempotency-Key，仅接收 release_id、purpose、input_ref、input_digest、deadline。输入须已在受控存储登记。摘要使用 bootstrap.execution.content_digest 的规范 JSON。202 返回 task_id、run_id、status_url、events_url。请求线程不执行模型。服务只接收已审核注册策略和固定发布。
- 受信工作进程将已验证的租约交给 AgentRuns.execute。执行结果以 M09 提交为准，部分完成和未知动作分开处理。用量引用由已装配的网关和费用端口提供。手动重试保留固定发布、原截止时间和预算上限，不复制结果。查询步骤只显示已复核过的输入输出引用。真实环境还需提供工作进程常驻调度、凭据与存储等部署装配。

## 用例与证据

|用例和轨道|复验内容|结论|
|---|---|---|
|TC-024-POS，OFFLINE|test_wp024_http、test_wp022_execution，固定输入、画像、策略、网关调用合同、异步回执和查询链接|PASS|
|TC-024-NEG，OFFLINE|test_wp024_http、test_wp022_execution，身份和参数覆盖、缺失端口、超时、撤销、非法输出和拒绝重定向|PASS|
|M06-FUNC，CONTRACT|test_wp022_contracts、test_wp022_execution、test_wp024_agent_runs，三种上下文、固定能力、策略、结构化输出、证据与回执，PG 会话和授权见 test_wp022_journal|PASS|
|M06-EDGE，CONTRACT|test_wp022_execution、test_wp024_agent_runs、test_wp024_journal_retry，双智能体、部分输出、取消与不明结果、会话隔离、无重复效果和预算引用复用|PASS|
|M09-FUNC，CONTRACT，WP-023 补充|test_wp023_m09_protocol 在真实 PG 中验证同事务创建、投递与重投、租约和稳定键、回执、检查点及事件。另见 test_wp020_contracts、test_wp020_tasks 与 test_wp021_worker|PASS|
|M09-EDGE，CONTRACT，WP-023 补充|test_wp023_m09_protocol 的四种真正并发取消次序、过期重领、晚到回执、未决对账与 SSE 序号。test_wp021_recovery 另执行真实子进程中断和 PG 断连|PASS|
|X-SSE-REVOKE，SECURITY，WP-023 补充|test_wp023_sse_revocation、test_wp023_sse_pg 和 test_wp023_human_scope_pg 对历史游标、待办对象、空闲期间撤权、令牌与身份切换执行拒绝检查|PASS|
|B12-E2E，E2E|test_wp024_agent_runs 六例，本机 ASGI、真实 PG，异步任务、节点和输入输出、暂停与恢复、待办、失败重试、部分成功、取消与续读。历史父子关系用隔离夹具验证查询和授权，多智能体执行另属 S05|PASS|
|TC-024-E2E-1，E2E|本机双智能体、应用重建、慢调用、取消及幂等通过，真实子进程重领另见 WP-021。Docker Desktop 启动超时，Docker API 返回 500，WSL 创建虚拟机报 HCS_E_SERVICE_NOT_AVAILABLE。没有完成指定容器环境的纵向重启演练|BLOCKED|
|TC-024-MODEL-2，MODEL|缺 IN02 的真实模型及额度批准，未调用|BLOCKED|

## 质量和恢复

- 完整回归退出 0，离线组 1462、PG 组 261，共 1723 项，零失败、零跳过。Ruff、格式、mypy 92 个源文件、注释、架构、密钥扫描、台账证据、静态自检、构建、锁文件、92 个包许可与 SBOM 通过。行覆盖 93.89%，分支 85.93%。旧 CAS、授权、预算、对账和联合发布的专项分支覆盖低于 90% 建议值。保留既有的 Starlette 与 httpx 弃用提醒，未查在线漏洞库或运行远程 CI。
- 容器预检实际命令和结果指纹在 container_preflight 内。尝试启动后已将 Docker Desktop 恢复为停止状态。未修改主机虚拟化、服务、启动策略或重启主机。需在可用的隔离容器环境重新执行包含应用进程重启的 TC-024-E2E-1，不能用上述 ASGI 测试替代。未输入任何真实审批或业务数据，未进行生产操作。
- 缺陷与复测沿用 DEF-005 至 DEF-013。本轮纠正前一交接漏计的 M09-FUNC、M09-EDGE、X-SSE-REVOKE。S03 容器用例通过前不能将 G-S03-E、STEP-048 或后继工作流标为通过。
