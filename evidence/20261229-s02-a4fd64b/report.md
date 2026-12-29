# S01 复测及 S02 工程报告（2026-12-29）

基线为 97d412a，验证版本为 a4fd64b。运行 Windows、Python 3.14.5、PostgreSQL 16.14 独占实例和 Redis 5.0.14.1 专用实例，使用随机生成的虚构租户、主体和测试审批。无真实签核、收费模型、客户业务资料或生产操作。

[逐项证据](results.json) 记录各轨命令、时间、退出码、测试节点、JUnit 和日志摘要、早期失败、制品指纹与覆盖率统计。报告中 $dir 指本次本地交付目录 deliverables/wp010-019-1229。仅归档脱敏后的节点，原始日志留在本地。结果文件 SHA256 为 a1702e0958b465f4e9d54a2a8ce05fa1c6bc2da1ff6a389b0d436abf595f6eb2。

## 整改与逐例复验

|工作包与用例|实际验证内容及测试映射|结果|
|---|---|---|
|WP-010，TC-010-POS、NEG、INTEGRATION-1|75c42a1 的 scheduler、outbox、queue。test_outbox、test_wp010_recovery、test_wp010_scheduler、test_redis_broker 覆盖真实入口、重启、并发抢占、回收、目标隔离、迟到回执、重复及乱序、摘要和事务回滚。首轮新增回归 9+3 失败|PASS|
|WP-011，TC-011-POS、NEG|7a0dbeb、4e0e20f、1164b1f、7585068。test_gates、test_wp011_ci 和真实门禁命令验证词法及 AST、假通过、证据、空报告、覆盖分母、许可证、供应链异常。转义换行和省略号负例首轮失败|PASS|
|WP-012，TC-012-POS、NEG、INTEGRATION-1|b0db8e3。test_observability 检查断开实际池连接后新 PID、依赖失败、Redis 探针、脱敏|PASS|
|WP-013，TC-013-POS、NEG、SECURITY-2、INTEGRATION-1|0acfa95。test_wp013_scope、test_security、test_wp013_identity 和 test_wp013_security。8 个新反例失败后整改，检查跨对象和版本、异常声明、委派有效期、撤销及 PG|PASS|
|WP-018，TC-018-POS、NEG|test_wp018_release_core、rollout、verify_core 及 R1–R3，验证不可变配置、依赖闭包、审批、暂停、灰度及回滚|PASS|
|M04-FUNC|test_wp018_release_contract、test_wp018_verify_contract，匹配 schema、能力、配置和固定版本合同|PASS|
|TC-018-SECURITY-2、M04-EDGE|test_wp018_*security、test_wp018_nullable_quantifiers、test_wp018_governance_pg，覆盖越权、同租户依赖、过期审批、未订阅、撤销、正则边界|PASS|
|TC-018-INTEGRATION-1|a4fd64b，bootstrap/releases、platform/releases/governed、security/pg_access。test_wp018_*integration、*_pg，真实时钟、两连接 CAS、在途固定、审计失败回滚。13 条新增 PG 检查通过。执行 alembic downgrade 0005、upgrade 0006，均退出 0|PASS|

STEP-035 前置 STEP-026/018/032/034 工程有效。重新评估 S01 的调度与质量门禁以及 M01 证据，复跑了 S01、S02 所有相关测试，未更改原验收定义。旧 R3 报告只作历史资料。本次验证了 658 条单元、267 条安全、105 条契约、3 条知识库 HTTP 集成、146 条其他集成，共 1179 条，失败 0、跳过 0。S02 工程必需 28/28。IN01 未提供，TC-013-E2E-3 阻塞。IN02 未提供，TC-016-MODEL-1、TC-017-MODEL-1 保持阻塞。

## 质量与限制

构建、Ruff、mypy、架构、注释、密钥、静态检查、历史证据、锁和 92 个公开包的 SBOM 与许可检查均退出 0。pip-audit 只在本机 dry-run，未查外部漏洞库。远程 CI 未运行。候选整体行 93.31%、分支 85.50%，授权、状态机、预算、对账、联合发布的分支覆盖仍低于 90% 建议值。Starlette 测试客户端存在已知弃用警告。未作正式技术准入。下一步 STEP-037。
