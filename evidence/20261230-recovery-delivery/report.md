# V3.0 Python 前置修复和六项集成复验

2026-12-30，集成候选 `6bfe387f6ddd6185d60c01f2ef9825b85313933f`，基线 `python@95b6873`。主智能体复核，三个隔离工作组分别负责网关与版本、运行与工具、目录与索引。范围为 S02、S03、S06、S07、S08 的受影响工作包。没有变更规格、执行图、测试定义、依赖锁或部署参数。

## 集成顺序与证据

1. 复审 STEP-031 至 046、073 至 078，[恢复基础链和 S02 工程门禁](../20261230-recovery-prerequisites/report.md)。STEP-079、080 的父子片权限、边界和续表复验见[首批报告](../20261230-recovery-foundation/report.md)。
2. 逐项核对前置后接入 STEP-093、099、097。分别由 `8b87d7c`、`6c1e2a7`、`881e322` 将记忆、工具、技能接入 `python/src/industrial_ai/bootstrap/app.py`。管理端需身份和受信策略，缺少配置时不安装相应路由。[目录和回执测试](../20261230-recovery-assets/report.md)记录 STEP-101、103 的首轮验证。STEP-103、104 工程通过后以 `42afad3` 接入 STEP-105。
3. STEP-101 使用 `capabilities/tools/invocation.py`、`runtime/task_engine/receipt_reader.py` 和 `bootstrap/tool_receipts.py`。后两处只为 M09 单智能体步骤读取原回执。运行数据仍由 M09 维护，M20 只登记首次发起及关联。STEP-103、105 在 `industry/assets` 里，签核、卡片和来源授权必须实时提供。
4. `python/migrations/versions` 由 0017 经 0018、0019、0020、0023 至 0024，编号间隔预留给独立包。4 个独占库均升级成功。新能力专库另已回退至 0017 再升级，持久化测试在随机隔离模式完整降到 base 再升级。升级仅建新表和相关约束。降级会移除相应数据，未在共享库或生产执行。上线前仍需另行备份、预发演练和审批。

## 组合回归

[命令、环境、时间、日志哈希、实际用例](results.json)，[逐包确认](review.json)，[与基线收集结果的差异](collection.json)。Windows PowerShell 7.7.0，Python 3.14.5，本机真实 PostgreSQL 16、Redis 5、ASGI、回环 HTTP 和隔离子进程，数据为本次代码提交内的虚构夹具。默认离线 2446 项通过，另选 438 项在各自独占的真实服务环境运行。四组分别 95、211、56、76 项。按用例去重后 2884 项通过，零失败、零跳过。按相同参数收集对照基线 2597 项，规范化夹具随机 UUID 后新增 287 项，其中单元 198、合同 12、集成 77。独立开发及中途复测未累加。

复跑时在该提交 `python/` 下设置 PYTHONPATH 为当前树 src、INDUSTRIAL_ENVIRONMENT 为 test。每组独享新建本地 PG，INDUSTRIAL_TEST_PG_URL 和 INDUSTRIAL_DATABASE_URL 指向同一测试库，使用 Redis 的组同时提供独享回环 INDUSTRIAL_TEST_REDIS_URL。按结果清单依次执行，-o 后的 `addopts=-ra --strict-markers` 必须为单个参数。测试完成后关闭临时服务。本次 lint、format、类型、中文注释和架构检查均为 0。Starlette 对 TestClient 的 httpx 依赖有弃用提示。未重新生成 SBOM，未将上述结果计作覆盖率、安全专项、真实模型或正式审批通过。

## 本次登记范围

执行 `python tools/validate_starter.py --self-test` 退出 0，[静态记录](graph.txt)含四个反例。逐项比对完整收集清单与五份 JUnit 记录时统一了路径分隔、类名格式及参数中的随机 UUID。两边 2884 个唯一用例完全一致。四批归档日志均核对 SHA-256。静态记录只用于证明规格与台账一致。

- WP024 的 5 项来自 [M06 与任务用例映射](../20261230-runtime/review.md)。TC-024 正反例使用 test_wp024_http 和 test_wp022_execution。M06 两项合同另含 test_wp022_contracts、test_wp022_journal 及 test_wp024_journal_retry。B12-E2E 使用 test_wp024_agent_runs 的六项，验证双智能体、续流、任务中心操作、历史授权、慢任务取消、部分结果和缺失绑定。容器端到端 TC-024-E2E-1 仍阻塞，G-S03-E 保持 28/29。
- WP041 的 TC-041-POS、NEG 使用 test_wp041_indexing 共 23 项，覆盖空间隔离、词法可见性、受限外发、复用时撤权、构建恢复、失败回执、代际切换与冲突。使用 M15 真实实现及离线端口夹具。2026-12-30 核对 [qdrant-client 实现](https://github.com/qdrant/qdrant-client/blob/v1.21.0/qdrant_client/qdrant_client.py)及[发布](https://github.com/qdrant/qdrant-client/releases)，复用锁定客户端类型。TC-041-INTEGRATION-1 仍需真实容器与批准的向量服务。
- WP051 工程 6 项见[逐项依据](../20261230-invocations/review.md)。最终 20 个测试含 4 个 test_wp051_b11 用例，使用本次实际生产端口取回执。真实应用与库存夹具使用两组本地 HTTP 服务。验证仅一次只读请求、预算拒绝、过期租约、跨任务、撤权及已提交对账。IN07 未获得授权。
- WP053 的 TC-053-POS、NEG 包括 test_wp053_cards 的 40 项，分别覆盖 I01 至 I12 授权、撤销及缺字段，资源引用版本冲突、缺来源、演示冒用及签核复用。test_wp053_approval 另在真实 PG 中验证专业审批拒绝、批准、发布和撤销，M04 仍然有效时也拒绝读取和重放。2026-12-30 核对 [Pydantic TypeAdapter](https://github.com/pydantic/pydantic/blob/v2.14.4/pydantic/type_adapter.py) 及实例再校验，复用已锁定版本。IN04 至 IN06 正式审核保持阻塞。

## 缺陷和待办

[缺陷登记](../../execution/DEFECTS.md)包含 DEF-066 至 079。最初本地拒答路径缺失提交复查，专项出现 AttributeError，a2cdd43 修复。组合类型检查发现 RowMapping 注解不一致，bbb007f 修复。资产卡首次 6 个反例失败，391ec2f 修复后再合入。9f57287 的 B11 集成通过但 Ruff I001 未过，6bfe387 修正后重跑全部检查。初次日志路径以仓库的 deliverables 目录为相对起点，见[失败复测清单](failures.json)。

工程前置允许集成的 6 项均已复验。32 项中余 26 项维持独立分支，按执行图归类，12 项仅依赖 048 路径，9 项仅依赖 082 路径，5 项同时依赖两条路径。未启用 Docker、未接真实企业系统与收费服务，无人工代签、推送或生产部署。恢复条件及复验次序见[交接](../../execution/HANDOFF.md)。
