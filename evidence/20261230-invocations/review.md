# WP-051 工具调用、对账与 B11 业务验证

## 变更与边界

2026-12-30，独立提交 `7d3a743`、`7fd21c0`，对应集成提交 `8ce77b7`、`67bb387`。DEF-078 修复了回查未知结果时只复核历史清单导致的权限缺口。按租户、项目和工具绑定当前定义，查证前后均复核工具读权及连接器读取和外发权限。M09 继续持有唯一执行回执。没有新增状态、迁移或依赖。

开发前核对 [HTTPX 发布记录](https://github.com/encode/httpx/releases)、[0.28.1 客户端](https://github.com/encode/httpx/blob/0.28.1/httpx/_client.py)与[超时用例](https://github.com/encode/httpx/blob/0.28.1/tests/test_timeouts.py)。复用项目锁定的 HTTPX 0.29.0 和 Uvicorn 0.58.0。应用与合成库存服务均监听系统分配的 127.0.0.1 端口，客户端禁用环境代理并拒绝重定向，库存服务只接受受控 GET。真实超时由回环服务等待触发。未连接任何企业、云端或收费服务，未使用 Docker。

## 实测记录

- 集成树 `67bb387` 的 Windows、Python 3.14.5、独立 PG 实测目录为 `deliverables/python-recovery/stage/20261230-212248-335/`，见 `environment.txt`、`pgtest.log` 和 `pgtest.xml`。迁移与 pytest 均退出 0。17 项全部通过，包含 9 项单元、7 项调用集成和 1 项 B11。Starlette 报告旧 TestClient 依赖将弃用。XML SHA-256 为 `0b5332afa1e84c6d6516a2163ceccab81343be4c22f7afcdd26c5de3bad15b2c`。
- 交叉引用 WP-050 授权与参数检查。集成树 `881e322` 的 `deliverables/python-recovery/stage/20261230-211918-647/pgtest.xml` 包含 47 项工具目录用例。XML SHA-256 为 `05a3a888c9cf981a22a811e9a791c57c7e9503719f39e816a86ccbbde285af4a`。未重复计入上述 17 项。
- 独立 101 工作树 `7d3a743` 的 `deliverables/20261230-invocations/20261230-211803-568/` 记录 Ruff、格式、注释、架构、mypy 与 9 项单元检查，均退出 0。追加 B11 后另行通过 Ruff、格式和注释检查。单独 101 分支尚无 WP-047、049 夹具，跨树直接收集会缺少导入。B11 在具备完整依赖的集成树实际收集和执行。
- 在已迁移的独立测试库和完整集成树 `python/`，指定该树的 `PYTHONPATH=src` 与显式 `INDUSTRIAL_TEST_PG_URL`。复跑命令为 `python -m pytest -q --tb=short -o addopts=-ra --strict-markers --junitxml=<新目录>/pgtest.xml tests/integration/test_wp051_b11.py tests/integration/test_wp051_invocation.py tests/unit/test_wp051_invocation.py`。使用独立新目录保存结果。

## 用例映射

以下名称位于 `python/tests/`，同名的 invocation 单元与集成文件按目录区分。正式状态及证据有效性以主控台账为准。

| Case | 路径与用例 | 已验证内容 |
| --- | --- | --- |
| TC-051-POS | `unit/test_wp051_invocation.py` 的 `test_exact_effect` | 精确匹配未提交及已提交 M09 回执，已提交须有输出引用。 |
| TC-051-NEG | 同文件 `test_ambiguous_receipt`、`test_read_only_adapters` | 7 种作用域、槽位、参数及结果状态错配，外部写、内部候选处理器冒用。 |
| TC-051-INTEGRATION-1 | `integration/test_wp051_invocation.py` 的 `test_duplicate_request_commits_once`、`test_timeout_queries_only_and_revocation`、`test_local_http_read_replays_only_original_receipt`、`test_http_unknown_reconciliation_and_live_egress`、`test_missing_adapter_blocks_dispatch_registration` | 合成 MES、ERP 回环 HTTP；并发同键只发起一次。真实超时和 503 进入未知，重复查证只读、回收外发授权后不再访问。缺失适配器零发起关联。 |
| M20-FUNC | 上述调用集成、B11 以及 `unit/test_wp050_tools.py` 的 `test_registered_contract_is_snapshotted`、`test_risk_classification_purpose_deadline_and_output`、`test_approval_must_be_current_and_content_bound`，`integration/test_wp050_tools.py` 的 `test_pinned_release_and_revocation`、`test_candidate_write_requires_full_live_scope` | 已登记协议及目标、M04 固定清单与审批、调用用途和预算引用不可替换、只读出口、内部候选写权限交集。授权窄化至合成请求，未对真实预算扣费或对外写入。 |
| M20-EDGE | 上述超时、撤权、重复和未知回执用例，以及 `unit/test_wp050_tools.py` 的 `test_nested_control_fields_rejected`、`test_arguments_fail_closed`、`test_duplicate_unknown_and_rebound_contracts_fail`、`test_router_does_not_expose_execution_or_accept_identity` | 拒绝控制字段、地址、脚本、提示及非结构化参数注入，禁止动态更换目的地或执行器。覆盖撤销项目、工具、连接器、调用方及发布授权。 |
| B11-E2E | `integration/test_wp051_b11.py` 的 `test_b11_memory_skill_tool_operations` | 同一合成身份经真实服务完成候选审查、纠错、停用、隔离、技能版本、工具批准与撤销。M05 固定两类依赖，M09 领取、登记意图及提交。真实回环只读一次，通过 `/api/v1/runs/{id}/steps` 读取一次尝试和一次回执。项目撤权后三组入口和旧记录均拒绝。 |
| TC-051-E2E-2 | 等待 IN07 | BLOCKED。真实企业 API、授权与数据缺失。回环测试包含对应模拟合同场景，仅计工程证据。 |

未替代独立生产批准、实际客户接口联调或生产执行。工具执行只经受控运行端口进入，管理 API 不开放通用调用入口。
