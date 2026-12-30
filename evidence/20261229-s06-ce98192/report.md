# 知识目录和原件隔离上传工程验收

V3.0 · S06 · WP-037 · STEP-073 / STEP-074。执行代码 `1d477cc`，日志测试修订与完整复测 `ce98192085b9180ddcd89463ce64d1814d4c1e47`。工程必需的 6 个唯一用例全部通过。S06 其余工作包、真实业务签核、技术准入与生产仍未完成。按用户要求暂缓 Docker。STEP-048 与 G-S03-E 不变。

## 交付和依赖

- 前置 STEP-026、028、018、022 已达 ENGINEERING_PASS。依据见 [LEDGER](../../execution/LEDGER.json) 和 [S02 复测](../20261229-s02-a4fd64b/report.md)。本包覆盖 M11-R01、M11-R02、R-037 和 M01 的调用边界，以及 B03、B04 的目录和上传部分。
- [目录服务](../../src/industrial_ai/knowledge/catalog/service.py)、[共享与事务](../../src/industrial_ai/knowledge/catalog/spaces.py)、[输入及输出](../../src/industrial_ai/knowledge/catalog/contracts.py)、[判定规则](../../src/industrial_ai/knowledge/catalog/policy.py)、[格式预检](../../src/industrial_ai/knowledge/catalog/scanning.py)、[隔离存储](../../src/industrial_ai/knowledge/catalog/blobs.py)。[路由](../../src/industrial_ai/interfaces/knowledge.py) 及 [装配](../../src/industrial_ai/bootstrap/knowledge.py) 使用服务端身份和目录工厂。新增 M05 在同一事务核验在用智能体的读取端口。
- [迁移 0011](../../migrations/versions/0011_knowledge_catalog.py) 仅新增六张表、约束、索引与保护触发器。对新库执行 Alembic upgrade head，复测独立 schema 的升级、降级和再升级。可审查 [实库结构](schema.json) 和 [11 个目录操作的 OpenAPI](openapi.json)。没有改动已有业务数据库。
- [执行记录](results.json) 包含命令、版本、退出码、耗时、脱敏输出、每组统计、关联节点、旧失败、覆盖分母与文件摘要。其 SHA256 为 `d56d2d6d5418b21d189b6d0d801cd0d41c6fa0424e3b769cbd60bede04bfeb6f`。本地原始记录在 `deliverables/wp037/`，均用虚构资料。

## 逐项证据

|Case 与轨道|检查内容与对应测试|结果|
|---|---|---|
|TC-037-POS · OFFLINE|test_wp037_policy 正向扫描与精确代际、test_wp037_http 的空间类型与命令、test_wp037_blobs 原件写入核验、test_wp037_scanning 六类合法输入|PASS|
|TC-037-NEG · OFFLINE|test_wp037_policy 错租户、缺失或错误回执、未扫码、未发布与删除状态，test_wp037_http 伪造字段和超限，test_wp037_blobs 缺失与损坏|PASS|
|TC-037-SECURITY-1 · SECURITY|test_wp037_scanning 65 项真实文件结构安全检查，test_wp037_catalog 的路径和压缩包、跨租户同名、撤权、原件缺失、整份删除和读取期权限变更|PASS|
|TC-037-INTEGRATION-2 · INTEGRATION|test_wp037_catalog 的真实 PG 事务、私有文件回读、ASGI 全路径、并发幂等和冲突、删除墓碑、孤儿回收、审计和投影事件，test_pg_persistence 的迁移往返|PASS|
|M11-FUNC · CONTRACT|test_wp037_http 和 test_wp037_catalog 覆盖公共、企业、项目、个人、智能体范围，显式共享、项目隔离、原版与密级、保留、代际绑定、引用复核和审批协议|PASS|
|M11-EDGE · SECURITY|test_wp037_catalog 逐项检查跨租户文件独立、无共享批准和资源 ACL 时拒绝、新版本扫描失败后旧链接可读、撤销后旧索引仍在但不能回传|PASS|

执行图重复列出的 M11-FUNC、M11-EDGE 各按其唯一 Case ID 统计一次。轨道存在重叠，不能相加推算测试总数。扫描和索引回执仅在测试进程以合成适配器演练。正式代码没有默认批准或模型实现。

## 缺陷与复测

- 初版五项安全反例实际失败。DEF-014 逐版复核整份删除，DEF-015 原件摘要和共享历史防改，DEF-016 M05 核实编号类型及状态，DEF-017 重放重新验证原件，DEF-018 耗时操作后再次检查权限。见 previous_attempts.red-auth 和 auth-retest，20 项复测通过。增加到 25 项实库测试后再次通过。
- DEF-019 首轮全量离线测试中拒绝日志用例受前序日志级别干扰。改为捕获两次请求并逐条精确核对。DEF-020 首轮全量数据库使用的临时库名不含 test，导致 1 项失败、4 项设置错误。重新创建符合隔离条件的专用库，保留所有保护检查。详见 previous_attempts.reg-offline、reg-pg 和 tests。
- 已重新评估 M05 注册表、应用装配、迁移与权限等共用路径。完整回归包含原有注册、任务中心、权限、隔离开发切片和数据库迁移用例。原有 Docker 和真实外部输入的阻塞不受影响。

## 质量与后续

Windows、Python 3.14.5、PostgreSQL 16.14、Redis 5.0.14.1。离线 1584 项、集成 286 项全部通过，零跳过，合计 1870 项。新增 122 项离线、25 项集成。行覆盖 94.08%，分支 86.62%。原有授权、状态机、预算、对账和联合发布的专项分支低于 90% 建议值。存在 Starlette 测试客户端的既有弃用提醒。锁文件、离线构建、Ruff、格式、mypy 102 文件、中文注释、架构、密钥、92 个公开包许可、SBOM 与 JUnit 统计检查通过。未执行远程 CI、在线漏洞查询或 Linux 实机测试。

正式服务需由 `create_app` 传入 `agent_access` 和 `catalog_factory`，每请求绑定授权上下文、私有对象存储、保留时长及适用的智能体、共享批准、扫描分级和索引核验端口。M01 另行授予空间和文档访问权限，创建命令不授予资源权限。公共与企业空间仍受同租户同项目和显式共享限制。跨租户分发不在本包开放。

上传使用 JSON Base64，工程保守上限 8 MiB，HTTP 请求 12 MiB。只对 TXT、CSV、MD、PDF、DOCX、XLSX 做结构预检，PDF 页数为可见标志预检，5 秒为协作式时限。处理操作只进行隔离扫描与分类。缺少可信扫描时禁止读取，缺少已核验索引或有效审批时禁止发布。真实杀毒、分类、索引、签核均未联调。文件系统要求服务独占私有目录及受控权限。清理函数只回收主库无引用的过期孤儿，保留策略和维护调度需在部署时配置。

下一项为 STEP-075 文档解析。未启动容器、付费模型、外发、试点或生产。
