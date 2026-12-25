# DS-0026｜STEP-032 WP-016 网关与 LLM · 合并树复验（A16 独立验证）

- 执行者：A16·DS 自动化测试
- 派发：A02·DS 项目管理（任务 DS-0026；依 A01·DS DS-0024 指令 + 书面裁定）
- 执行时间：2026-12-25 18:19 起（Asia/Shanghai；证据写入约 18:30）
- 结论先行：**TC-016-POS / TC-016-NEG / TC-016-SECURITY-2 在合并树上的工程必需复验全部 PASS；A13 报告的四轨 40 个失败全部闭环（无新增非预期失败）。但 A01 列入 STEP-032 合并树复验前置清单的 F6「账本级 attempt 对账」独立复验 FAIL（2 个保留失败断言：中间尝试只在网关内存 AttemptRecord 与审计事件中，未进入已验收 M02 的账本/对账；`PgBudgetService.record_attempt` 不存在 → `getattr(..., None)` 静默 no-op）。建议 STEP-032 state = FAIL（F6 缺陷，转 A03/A09/A13/A01；非环境性 BLOCKED）。TC-016-MODEL-1 仍 BLOCKED（IN02=NOT_PROVIDED）。**

## 1. 环境、基线与分支

| 项 | 值 |
|---|---|
| 集成分支/基线 | `integration/ds-S02` @ `b3d117194dc8c22c6168cc0585fb50afd2b36810`（A13 DS-0025 合并树；A16 只读该分支） |
| 本轮分支 | `feat/ds-DS-0026-step-032-wp-016-reverify-merged`（自 `b3d1171` 拉出；未 merge/push/rebase，未动 master 与原 integration 分支） |
| 本轮 worktree | `…/ds/A16-automation-qa/worktrees/DS-0026`（新建；未复用/修改 DS-0022 等旧 worktree；未触碰 A13 DS-0025 或 A09/A18 worktree） |
| DS-0022 验证基础 | cherry-pick `986297e1ea7f64a35b47da73ee530796b06249e6`（原 DS-0022 验证提交；其后按合并树整改语义适配，见 §3） |
| 本轮证据提交 SHA | 见 A02 交付回执（本文件无法自引用所在提交哈希） |
| Python / uv | 3.14.5 / 0.11.20；`uv sync --frozen` exit 0（新建本 worktree .venv，`uv.lock` 未改写） |
| 测试/静态工具 | pytest 9.2.0、ruff 0.17.8、mypy 2.5.0、alembic 1.20.1 |
| 真实 PG | PostgreSQL 16.14，`localhost:5432`；**仅使用自建隔离库 `s01_migration_test_ds0026`**（未触碰共享 `s01_migration_test` 或 ds0020/0023/0025） |
| 真实 Redis | `localhost:6379/0`，PING=True（A02 实核的 5432/6379 可达；54329/6399 未监听，未使用） |
| 迁移 | `alembic heads` → `0004 (head)`；隔离库 `alembic upgrade head` 从空库 0001→0002→0003→0004 exit 0；`alembic current` → `0004 (head)`；0004 四张表存在 |
| 环境变量 | unit/security/contract 不设 PG/Redis 变量（离线）；alembic/integration 设 `INDUSTRIAL_TEST_PG_URL` / `INDUSTRIAL_DATABASE_URL` = `postgresql+psycopg://postgres@localhost:5432/s01_migration_test_ds0026`，`INDUSTRIAL_TEST_REDIS_URL=redis://localhost:6379/0`；全程 `UV_NO_SYNC=1`、`PYTHONUTF8=1` |
| 真实外发 | **零**：全部用例为 httpx.MockTransport 或本地 127.0.0.1 HTTPServer，不发起真实 provider 调用/付费；IN02 相关仍 BLOCKED |

## 2. 结论摘要

| 项 | 结果 |
|---|---|
| A13 报告 40 个失败（unit 27 + security 7 + integration 6） | **全部闭环**：最小补 `policy_revision` + 仅测试侧跨 WP 装配适配后，原 40 例全部 PASS |
| 最终四轨（除 F6 保留失败外） | unit **355 passed / 0 failed**；security **47 passed**；contract **36 passed**；integration **74 passed / 2 failed（仅 F6 缺陷断言）**；四轨 skipped 均 0 |
| M02-FUNC / M02-EDGE 合并树复验 | **PASS**（真实 PG + 真实 M01 EgressPolicy + WP-016 治理端口；8 个新增集成用例 + 2 个新增 unit 配额用例全 PASS；既有 WP-015 测试全 PASS） |
| F6 账本级 attempt 对账 | **FAIL（缺陷）**：2 个保留失败断言；内存 AttemptRecord 与审计有记录，但 M02 账本/对账无行、无 attempt/ordinal 口径，PgBudgetService 无 record_attempt → 静默 no-op。未自行改 M02/实现 |
| AD-1 flaky 回归 | **PASS**：`test_payload_content_absent_from_error_details` 连续 30 次运行 30/30 exit 0（30 passed） |
| 原有 `test_defect_*` 5 项 + WP-014/015 边界 | **PASS**（在合并树 integration/security/unit 轨内实际运行通过） |
| TC-016-MODEL-1 | **BLOCKED**（IN02=NOT_PROVIDED；无真实 provider/合同/区域/预算/审批，未真实外发，不伪造 MODEL 证据） |
| 建议 STEP-032 state | **FAIL**（F6 缺陷为唯一失败；TC-016-POS/NEG/SECURITY-2 本身 PASS；复验不等于验收，最终由 A04/A01 裁定） |

## 3. 改动清单与理由（全部为测试侧/证据，未改任何生产代码）

### 3.1 最小装配适配（A13 根因：WP-014 已验收 `EgressPolicy.__init__` 必填 `policy_revision`）

| 路径 | 变更 | 理由 |
|---|---|---|
| `tests/unit/_wp016_helpers.py` | `EgressPolicy(..., policy_revision=1)` | 与同文件 grant `policy_revision=1` 一致；不改断言/不跳过 |
| `tests/security/test_wp016_security.py` | 同上 | 同上 |
| `tests/integration/test_wp016_integration.py` | 同上 | 同上 |
| `tests/unit/_wp016_verify_helpers.py` | 同上（移植自 DS-0022） | 合并树已验收 M01 签名 |

### 3.2 新暴露的跨 WP 测试装配不兼容（仅测试侧，非生产缺陷）

已验收 M01（WP-014 edf584b）生产语义：仅 https 域名、端口 443、拒绝 IP 字面量；已验收 M03 整改 F3 也要求出站 `OutboundGuard` 严格缺省（真实 DNS）。WP-016 旧测试/移植测试使用离线假域名 `llm.test`/`provider.test` 与本地 `http://127.0.0.1:<port>` HTTPServer，因此需要测试装配适配；生产代码不动、断言不放宽：

| 路径 | 变更（测试装配） | 理由 |
|---|---|---|
| `tests/unit/_wp016_verify_helpers.py` | 新增 `make_test_guard()`（`provider.test` stub 解析为公网文档地址 93.184.216.34）；`EndpointRegistry`/adapter/gateway 注入该 guard；`region_allowlist` 缺省显式 `{"cn-east"}`；`EgressPolicy` 补 `policy_revision=1`；可选 `quotas: QuotaGovernor` 注入 `BudgetService` | 对齐已验收 F3 出站硬控制与 F3 区域白名单缺省拒绝；固定时钟、零真实外发；为新增 M02 配额复验提供装配入口 |
| `tests/unit/test_wp016_verify_adapter.py` | `_adapter()` 注入 `egress_guard=make_test_guard()` | 适配器默认严格 DNS；`provider.test` 离线 stub，协议/错误矩阵断言不变 |
| `tests/security/test_wp016_verify_security.py` | 新增 `_test_guard()`（`llm.test` stub 解析）；半接入用例的 adapter/gateway 注入 guard；`EgressPolicy` 补 `policy_revision=1`；`region_allowlist={"cn-east"}` | 同上；安全断言原样保留 |
| `tests/integration/_wp016_loopback_policy.py`（新） | `LocalLoopbackEgressPolicy(EgressPolicy)` 测试子类：仅对 `http://127.0.0.1` 本地测试服务绕过 URL 级 scheme/IP 检查，其余全部走父类 `evaluate` 的 grant/版本/用途/分级/白名单/策略版本/审计判定 | 已验收 M01 生产策略拒绝明文/IP；本地真实 HTTP 集成测试需 `127.0.0.1` 随机端口（等价已有 `OutboundGuard(allow_insecure_loopback=True)` 测试基线）。仅测试子类，生产代码/生产装配不使用 |
| `tests/integration/test_wp016_integration.py` | `_rich_stack` 的 EgressPolicy 换为 `LocalLoopbackEgressPolicy`（保留 `policy_revision=1`） | 同上；原 6 例失败闭环 |
| `tests/integration/test_wp016_verify_integration.py` | 移植后同用 `LocalLoopbackEgressPolicy`；补 `policy_revision=1`、loopback guard、`region_allowlist={"cn-east"}`、adapter/gateway egress_guard | 同上；断言原样保留 |

### 3.3 AD-1 flaky 修复（A01 裁定 4）

- 文件：`tests/security/test_wp016_security.py::test_payload_content_absent_from_error_details`。
- 变更：值/原文泄露检查前过滤 `d.type != "correlation_id"` 的明细后再断言 `"42"` 与 `"机密内容"` 不在其中；`"secret_note"` 的全文（`problem.to_problem()` 的 `problem_text`）检查原样保留。
- 理由：`correlation_id` 是随机关联 UUID，其十六进制字符串可能偶然含 `"42"`，导致安全断言误报（A18 30 次失败 5 次）；它不是载荷值。未放宽任何安全属性，不删/不跳测试。
- 结果：连续 30 次运行 30/30 PASS（见 §7）。

### 3.4 DS-0022 验证测试移植与适配（按合并树 ff9d8eb + WP-014/015 已验收语义重验）

- cherry-pick `986297e` 的 6 个验证测试文件 + 原证据；沿用并适配，**不照搬旧断言**，旧证据改名保留为 `evidence/step-032-wp-016-verification-ds0022-historical.md` 并加历史说明。
- `tests/unit/test_wp016_verify_gateway.py`（23 unit 中 14 例）：内容未改；其依赖的 helper 已适配 guard/region/policy_revision，全部 PASS。
- `tests/unit/test_wp016_verify_adapter.py`（9 例）：仅注入 guard，全部 PASS。
- `tests/security/test_wp016_verify_security.py`（7 例）：注入 guard/region/policy_revision，全部 PASS。
- `tests/contract/test_wp016_verify_contract.py`（9 例）：未改，全部 PASS。
- `tests/integration/test_wp016_verify_integration.py`（5 例）：本地真实 HTTP 装配适配（loopback policy/guard/region/policy_revision），全部 PASS。
- `tests/unit/_wp016_verify_helpers.py`：上述装配适配为移植测试共用。

### 3.5 本轮新增独立复验测试（M02-FUNC/EDGE + F6）

| 路径 | 新增用例 | 类型 |
|---|---|---|
| `tests/unit/test_wp016_verify_m02_merged.py` | `test_m02_quota_governor_layered_budget_blocks_before_http`；`test_m02_quota_governor_rate_limit_through_governance_port` | 新测试（M02 QuotaGovernor 分层限额/速率经 WP-016 治理端口；2 passed） |
| `tests/integration/_wp016_m02_stack.py` | 真实 PG 复验装配 helper（PgBudgetService + EgressPolicy + StandardGovernancePort + ModelGateway + MockTransport + stub guard；不真实外发） | 新测试 helper |
| `tests/integration/test_wp016_verify_m02_merged.py` | 8 例（见 §5 映射） | 新测试（8 passed） |
| `tests/integration/test_wp016_f6_attempt_reconciliation.py` | 2 例 F6 账本级对账（**保留失败断言，预期 FAIL**） | 新测试/缺陷复现（2 failed） |

未改：`src/**`、`migrations/**`、`specs/**`、`execution/**`（含 LEDGER/HANDOFF）、`PACKAGE_MANIFEST.sha256`、`pyproject.toml`、`uv.lock`、`tests/conftest.py`、`tests/integration/test_s02_platform.py`、WP-013/014/015 既有测试。未写 LEDGER/HANDOFF，未 push/merge master。

## 4. 四轨与门禁真实执行（命令 + 退出码 + 计数）

### 4.1 修复前对照 / A13 40 失败闭环

| 阶段 | 命令 | exit | 结果 |
|---|---|---:|---|
| A16 复现修复前基线（合并树 b3d1171） | `uv run pytest tests/unit -q` | 1 | **27 failed, 303 passed**（27 个 `TypeError: EgressPolicy.__init__() missing 1 required positional argument: 'policy_revision'`），与 A13 一致 |
| 仅补 `policy_revision`（+DS-0022 移植测试已 cherry-pick） | `uv run pytest tests/unit -q` | 1 | 20 failed, 333 passed：A13 的 27 个 unit 与 7 个 security 已闭环；20 个为移植验证测试需已验收 F3 guard/region 语义（随后 §3.2 适配）；integration 仍 8 failed（4 个原 A09 本地 HTTP 用例的二类跨 WP 不兼容 + 4 个移植本地 HTTP 用例） |
| §3.2 测试装配适配后 + 新增 M02/F6 前 | 见下最终行 | — | 原 A13 40 例全部 PASS；移植 44 例全部 PASS |
| **最终 unit** | `uv run pytest tests/unit -q` | **0** | **355 passed, 0 failed, 0 skipped**（1 warning: starlette TestClient deprecation，既有） |
| **最终 security** | `uv run pytest tests/security -q -m security` | **0** | **47 passed, 0 failed, 0 skipped** |
| **最终 contract** | `uv run pytest -q -m contract` | **0** | **36 passed, 0 failed, 0 skipped, 472 deselected** |
| **最终 integration** | `uv run pytest tests/integration -q -m integration`（真实 PG `s01_migration_test_ds0026` + Redis 6379/0） | **1** | **74 passed, 2 failed, 0 skipped**（2 failed 仅为 F6 新增缺陷断言：`test_f6_retry_then_success_attempts_persisted_in_m02_reconciliation`、`test_f6_exhausted_retries_attempts_persisted_in_m02_reconciliation`；无其他失败） |

> 计数构成：unit 355 = A13 基线 330（303+27）+ DS-0022 移植 23 + 新增 M02 quota 2；security 47 = 原 40（33+7）+ 移植 7；contract 36 = 原 27 + 移植 9；integration 76 = 原 61（55+6）+ 移植 5 + 新增 M02 8 + F6 2（2 failed）。skipped 均为 0。

### 4.2 静态质量门禁（最终代码）

| 命令 | exit | 结果 |
|---|---:|---|
| `uv run ruff check src tests tools migrations` | 0 | All checks passed!（含 migrations） |
| `uv run mypy` | 0 | Success: no issues found in 48 source files |
| `uv run python tools/check_comments.py` | 0 | 注释规范检查 PASS（中文多行 Docstring） |
| `uv run python tools/check_architecture.py` | 0 | 分层架构检查 PASS |
| `uv run python tools/check_secrets.py` | 0 | 密钥扫描 PASS |
| `uv run python tools/validate_starter.py --self-test` | 0 | Negative fixture checks: 4；静态包 PASS（仅规格静态校验，非产品验收） |
| `git status --porcelain` | 0 | 提交后为空（工作树干净） |
| 冻结/锁核对：`git diff b3d1171 --stat -- src migrations specs execution PACKAGE_MANIFEST.sha256 pyproject.toml uv.lock tests/conftest.py tests/integration/test_s02_platform.py` | 0 | **空**（零改动；未改冻结/锁/M01-M02 实现/A09 保留授权文件） |

### 4.3 迁移与真实依赖

| 命令 | exit | 结果 |
|---|---:|---|
| `uv sync --frozen` | 0 | 新建 DS-0026 `.venv`；锁定未变 |
| `uv run alembic heads` | 0 | `0004 (head)`（单 head） |
| `uv run alembic upgrade head`（隔离库 s01_migration_test_ds0026） | 0 | 0001→0002→0003→0004 全成功；`alembic current`=`0004 (head)` |
| Redis PING（`redis://localhost:6379/0`） | 0 | True；PG `SELECT version()` = PostgreSQL 16.14 |
| 端口核实 | 0 | 5432/6379 可达；54329/6399 not listening → 未使用 |

## 5. M02-FUNC / M02-EDGE 合并树复验映射（已验收 WP-015 222fb11 + WP-016 治理端口真实交互）

全部为真实 PostgreSQL 隔离库上的 `PgBudgetService`（`platform/resources/ledger.py` + 迁移 0004 权威表）、真实 `BudgetLedgerRepository`、真实 M01 `EgressPolicy(policy_revision=1)` + `AuditWriter`、真实 WP-016 `StandardGovernancePort` / `ModelGateway` / `HttpxProviderAdapter`；传输为 MockTransport（不真实外发）。每个用例独立 uuid4 租户/根任务隔离。

| 需求点 | 独立用例（文件） | 断言要点（结果） |
|---|---|---|
| M02-FUNC 预占→成功结算 + 价格版本 + 审计链 | `test_wp016_verify_m02_merged.py::test_m02_pg_success_settle_idempotent_and_audit_chain` | HTTP 恰 1 次；budget_reservation 1 行 status=settled、reserved_minor=32768、price_revision=1；根账本 available=999960/reserved=0/spent=40 且合计=1_000_000；usage_receipt 1 行；审计含 egress.evaluate/egress.authorize/model_gateway.invoke allowed=True；**PASS** |
| 幂等收据（不重复扣款） | 同上 + 既有 `test_wp015_contract.py` / `test_wp015_ledger.py` | 用治理幂等键 `cmpl-ds0026-ok:{request_id}` 对 `repo.settle` 重复提交 → `SettleOutcome.IDEMPOTENT`；spent 仍 40、receipt 仍 1 → **PASS** |
| M02-EDGE 失败释放 | `test_m02_pg_failure_release_restores_ledger` | 5xx 限 1 次重试共 2 次传输后 PROVIDER_UNAVAILABLE；reservation released；available=1_000_000/reserved=0/spent=0；receipt=0；审计 allowed=False → **PASS** |
| M02-EDGE 取消→PENDING 对账 | `test_m02_pg_cancel_pending_writes_reconciliation_and_keeps_reserved` | should_cancel=True → EFFECT_UNKNOWN、零传输；reservation pending；available=967232/reserved=32768/spent=0（不伪造零）；usage_reconciliation 1 行 status=pending、repair_key=`recon:<rid>`、tenant 正确 → **PASS** |
| M02-EDGE 价格未知/过期 fail-closed | `test_m02_pg_price_unknown_fail_closed_zero_transport_zero_reservation`（missing/expired 参数化） | PRICE_UNKNOWN；零传输；零 budget_reservation 行；账本 available=1_000_000 不变 → **PASS**（2 例） |
| M02-EDGE 父子划拨 | `test_m02_pg_parent_child_carve_through_request_reservation_id` | `PgBudgetService.reserve` 建父预留 32768；网关 `request.reservation_id` 作父→子 32768；child.parent_reservation_id=父、settled；父 reserved_minor 32768→0、ledger reserved 0/spent 40/available 999960；父子合计与根账本平衡 → **PASS** |
| M02 配额（QuotaGovernor 分层最严/速率） | `tests/unit/test_wp016_verify_m02_merged.py` 2 例 | 租户 1.0 与项目层 0.02 取最严→QUOTA_EXCEEDED、零传输、零预留；速率 1 次/分钟后第二次 RATE_LIMIT、零新增传输、仅 1 条 settled 预留 → **PASS** |
| M03 配额（RateLimiter 经治理端口） + M02 释放 | `test_m03_rate_limit_via_governance_port_releases_reservation_balance` | 首次 settled；第二次 RATE_LIMIT 且传输仍 1 次；reservation 状态集合 {released, settled}；账本恢复 999960/0/40 → **PASS** |
| M01 外发门禁协同 | `test_m01_egress_denied_zero_transport_zero_m02_reservation` + 上述全部成功路径 | 无有效 grant→EGRESS_DENIED、零传输、零 reservation、账本不变；所有成功/失败路径均经真实 EgressPolicy.evaluate + policy_revision=1 grant 匹配 → **PASS** |
| 既有 WP-015 contract/集成测试在合并树跑通 | `pytest -q -m contract` / `pytest tests/integration -q -m integration` | WP-015 contract 全 PASS（在其 36 contract 内）；integration 中既有 WP-015 集成（含 `test_defect_*` 5 项）全部 PASS → **PASS** |
| 既有 WP-014/015 边界检查 | 同上四轨 | 全部 PASS（见最终计数；无失败） |

**F6 对账的边界说明**：M02 自身在「未知费用 PENDING → usage_reconciliation」「成功结算/幂等」「释放」「父子划拨」上行为正确（上表全 PASS）；F6 失败点不是上述账本正确性，而是**中间尝试（被放弃的 5xx 重试）未在 M02 权威对账表落任何可追溯记录**（见 §6）。

## 6. F6 账本级 attempt 对账复验（FAIL，保留失败断言）

### 6.1 结论

**FAIL / 缺陷 F6-DS0026-01。** 已验收 M02（222fb11：budget.py、ledger.py、迁移 0004）没有 attempt/ordinal 口径，`PgBudgetService` 没有 `record_attempt` 方法；WP-016 `StandardGovernancePort._record_attempt`（governance.py）在审计 `model_gateway.attempt` 后 `hook = getattr(self._budget, "record_attempt", None); if callable(hook): ...` → None → **静默 no-op**。中间尝试只存在于网关进程内存 `AttemptRecord` 列表和审计事件中，**不属于 M02 账本/对账**。

### 6.2 独立复验（真实 PG；`tests/integration/test_wp016_f6_attempt_reconciliation.py`）

| 用例 | 场景 | 观测（真实执行） | 结果 |
|---|---|---|---|
| `test_f6_retry_then_success_attempts_persisted_in_m02_reconciliation` | 前两次 500、第三次 200；max_retries=2 | gateway.attempt_records() attempt_no=[1,2]；audit `model_gateway.attempt` 2 条；reservation status=settled；**usage_reconciliation rows=0**；`PgBudgetService.record_attempt callable=False`；`budget_reservation/usage_reconciliation` attempt/ordinal 列=[] | **FAIL**（保留断言 `len(recon) >= 2` → 0>=2） |
| `test_f6_exhausted_retries_attempts_persisted_in_m02_reconciliation` | 全部 500、max_retries=2 耗尽；预留 released | 3 次传输；gateway.attempt_records() attempt_no=[1,2]；audit 2 条；reservation status=released；**usage_reconciliation rows=0**；record_attempt callable=False；attempt/ordinal 列=[] | **FAIL**（保留断言 `len(recon) >= 2` → 0>=2） |

> 观测来自最终 integration 运行的失败诊断原文（两个用例均按预期真实失败，不是 xfail/skip）：
> `gateway.attempt_records() attempt_no=[1, 2]; audit action=model_gateway.attempt count=2; PgBudgetService.record_attempt callable=False; M02 attempt/ordinal columns=[]; usage_reconciliation rows=0`

### 6.3 定位（只读核对，未改实现）

- `src/industrial_ai/platform/model_gateway/governance.py`：`StandardGovernancePort._record_attempt` 写审计后 `getattr(self._budget, "record_attempt", None)`；不存在即静默返回。
- `src/industrial_ai/platform/resources/ledger.py`（PgBudgetService）：无 `record_attempt`；`usage_reconciliation` 仅在 `mark_reservation_pending`（settle_unknown）时插入 pending 行（repair_key `recon:<id>`）。
- `src/industrial_ai/platform/resources/budget.py`（内存 BudgetService）：无 `record_attempt`。
- `migrations/versions/0004_authoritative_resources_m02.py`：`usage_reconciliation` 列为 id/tenant_id/reservation_id/status/repair_key/source_cursor/row_version/created_at/updated_at，无 attempt/ordinal 列；`budget_reservation` 也无 attempt 口径。
- 结论：A01 裁定 3 的「账本级 attempt 对账」在合并树上不成立；**不把审计/内存记录当作对账**，未自行改 M02/实现，保留失败断言并建议转 A03/A09/A13/A01。

### 6.4 解除建议（仅建议，不越权实现）

需 M02 权威对账口径（或专门账本表/列）能按 reservation_id 记录每次被放弃尝试的 ordinal/outcome/时间并与 M02 事务一致写入，由 WP-016 `record_attempt` 钩子对接；补齐后重跑本文件 2 例与全套四轨。归属交 A01 裁定（A03/A09/A13）。

## 7. AD-1 回归（A01 裁定 4）

- 修复文件：`tests/security/test_wp016_security.py::test_payload_content_absent_from_error_details`（详见 §3.3）。
- 回归命令：`uv run pytest tests/security/test_wp016_security.py::test_payload_content_absent_from_error_details -q -m security` 连续 30 次（逐次新进程，随机 UUID 重新生成）。
- 结果：**30/30 exit 0，30 passed，0 failed**（每次 `1 passed`；日志见执行环境运行记录，最终 security 轨 47 passed 亦包含该例）。

## 8. 缺陷 / 观察 / BLOCKED 与建议

| 编号 | 类型 | 内容 | 状态/归属 |
|---|---|---|---|
| F6-DS0026-01 | **开放缺陷（阻断 STEP-032 工程复验）** | 已验收 M02 无 attempt 口径、`PgBudgetService.record_attempt` 缺失 → `getattr(...,None)` 静默 no-op；中间尝试只在 gateway 内存 AttemptRecord + audit，`usage_reconciliation` rows=0、无 attempt/ordinal 列；2 个真实 PG 断言保留 FAIL | 交 A02/A01 → 建议 A03/A09/A13；由 A01 裁定修复归属；未自行改实现 |
| ADAPT-DS0026-01 | 已闭环（测试侧，非生产缺陷） | 已验收 M01 `EgressPolicy` 必填 `policy_revision` 导致 WP-016 夹具/用例 TypeError（A13 40 失败根因） | 已在 3 个测试文件 + 移植 helper 补 `policy_revision=1`（与 grant/策略版本一致）；未改生产 |
| ADAPT-DS0026-02 | 已闭环（测试侧，非生产缺陷） | 已验收 M01 只允许 https/443、拒绝 IP；本地真实 HTTP 集成栈需 `127.0.0.1:<随机端口>`（原 A09 4 例 + 移植 4 例受影响） | 新增仅测试用 `LocalLoopbackEgressPolicy`（只放行 127.0.0.1 http 测试服务，其余父类判定）；生产 M01/M03 不动、断言不改；测试内 stub guard 对齐 F3；已全部 PASS |
| OBS-DS0026-01 | 观察 | 既有 `test_wp016_security.py` 的 AD-1 在 ff9d8eb 中的初版修复仍把 `correlation_id` 包含在 `details_text` 中（UUID 偶含 "42" 仍可能误报） | 本轮按 A01 过滤 `type != "correlation_id"` 后 30/30 PASS；保留 `secret_note` 全文断言 |
| BLK-DS0026-01 | **BLOCKED（非工程必需/正式轨）** | TC-016-MODEL-1：IN02=NOT_PROVIDED，无真实 provider/合同/区域/预算/审批 | 未发起任何真实外发/付费；不伪造 MODEL 证据；OBS-2 等仍待 A01 裁定，不在本轮扩围 |
| — | 无其他开放失败 | 四轨除 F6 2 例外全部 PASS；原 40 失败全部闭环；无新增非预期失败 | — |

**建议**：STEP-032 state = **FAIL**（仅因 F6-DS0026-01 开放；TC-016-POS/NEG/SECURITY-2 与 M02-FUNC/EDGE 均 PASS；复验不等于验收，最终由 A04 独立复核 / A01 裁定）。F6 修复后重跑本文件 F6 2 例 + 四轨 + 静态门禁即可复审；修复前不建议推进至验收绿。

## 9. 冻结/锁与提交核对

- `git diff b3d1171 --stat -- src migrations specs execution PACKAGE_MANIFEST.sha256 pyproject.toml uv.lock tests/conftest.py tests/integration/test_s02_platform.py` **为空**。
- `git status --porcelain`（提交后）**为空**；`uv.lock`/`pyproject.toml` 未改；未改 `evidence/step-031-*`、`execution/LEDGER.json`、`HANDOFF.md`、`specs/**`、WP-013/014/015 既有测试。
- DS-0022 旧证据保留：`evidence/step-032-wp-016-verification-ds0022-historical.md`（原样内容 + 历史说明）；本轮当前证据为本文件。
- 未 merge/push、未改写 integration/ds-S02、未动 master、未触碰他人 worktree/分支。
- 本文件与测试改动不含任何 secret；全部为离线/本地测试注入值引用。
