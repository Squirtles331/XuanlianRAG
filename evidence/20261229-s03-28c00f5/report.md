# S03 工作进程与中断恢复报告（2026-12-29）

V3.0 WP-021，STEP-041、042，提交 28c00f5。前置 [STEP-040](../20261229-s03-6e3139e/report.md) 与 [STEP-020](../20261229-s02-a4fd64b/report.md) 已工程通过。R-021 实现位于 src/industrial_ai/runtime/task_engine/{worker,leases,effects,service}.py、infrastructure/persistence/models.py、migrations/versions/0009_worker_recovery.py。增加到期扫描、检查点与工作权复核、显式意图和权威提交。迁移新增重试及回执完成时间和两个查询索引。在本次独占库执行 0008 → 0009 → 0008 → 0009，退出 0。

## 逐例验证

[逐项结果](results.json)的 SHA256 为 22b3e2ee72b968e6565c5788e1fd5d208116b6f70ad80a562d3a88981a8e945b。含命令、时间、提交、冻结清单与锁文件摘要、测试节点、退出码、构建、覆盖率与原始结果摘要。Windows、Python 3.14.5、PostgreSQL 16.14 和 Redis 5.0.14.1 本机隔离实例。独立虚构租户和进程内生成的签名资料，未使用真实企业凭据。另在提交前执行 python -m pytest -m recovery tests/integration/test_wp021_worker.py tests/integration/test_wp021_recovery.py tests/integration/test_wp021_effects.py -q，14 项通过。以下均为本次提交完整复验，退出 0。

|用例|轨道及实测范围|结果|
|---|---|---|
|TC-021-POS|OFFLINE，test_wp021_leases，稳定动作键、续期、工作权及恢复分支|PASS|
|TC-021-NEG|OFFLINE，test_wp021_leases、test_wp021_security，过期边界、错持有者、旧栅栏、无效字段及不明结果禁止盲重试|PASS|
|TC-021-RECOVERY-1|RECOVERY，test_wp021_recovery 在实际 spawn 子进程领取提交后终止本次进程，推进该租约至到期并重领。断开本次专用 PG 连接，检查步骤、事件和尝试一起回滚及重连。test_wp021_worker 从 Redis 重复投递并检查唯一收件，覆盖未收到通知的主库恢复、取消、超时、续租和尝试上限|PASS|
|X-FENCE-LATE|test_wp021_recovery 新尝试提交后拒绝旧栅栏，只有一次成功和一个权威输出。取消后的迟到回执被拒绝|PASS|
|X-EFFECT-UNKNOWN|test_wp021_effects、test_wp021_worker，合成外部动作登记后分别模拟无确认超时、执行中取消和租约到期，PG 保留 unknown，运行待对账，不自动重试，不登记成功时间|PASS|

## 门禁与限制

本次全量复测包含迁移、Outbox、状态机和授权，1275 项离线组与 194 项集成组通过，失败 0、跳过 0。Ruff、格式、mypy 81 个源文件、中文注释、架构、密钥、证据、静态自测、构建、锁、SBOM 与 92 个公开包许可证核查通过。整体行覆盖 93.76%，分支 85.77%。授权、底层 CAS、预算、对账与联合发布分支覆盖仍低于建议值。Starlette TestClient 返回已登记的 httpx 弃用告警。未运行在线 CVE、远程 CI 或生产镜像。

本包工程通过。实现限授权单智能体首步，不执行外部模型。动作准入端口未配置时拒绝登记，真实付费动作须通过预算和相应网关。未知结果需独立取得对账结论，测试没有发起真实外部动作。下一项 STEP-043 为 M06 运行上下文及网关装配，STEP-045 的 SSE 与人工待办亦满足工程前置。真实身份、模型调用、企业数据、试点和发布均无外部批准。
