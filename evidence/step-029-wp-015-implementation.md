# DS-0009｜STEP-029 WP-015 额度与计费实施

- 执行者：A13·DS Python 开发
- 派发：A02·DS 项目管理（依 A01·DS 本轮补充指令，任务 DS-0009，自 DS-0003 计划线 W2 派生）
- 时间：2026-12-24（UTC+08:00）
- 结论先行：**STEP-029 建议 state = IMPLEMENTED**（实施/准备完成，全部工程必需 Case 经自测通过；最终由 A10 复核、A01 裁定，本轮不写 LEDGER/HANDOFF）。

## 1. 环境指纹

| 项 | 值 |
|---|---|
| 基线 | `feat/ds-DS-0006-ledger-backfill` @ `c30eac98f2264aa935d48f1dfc065cd578ef7791` |
| 工作分支 | `feat/ds-DS-0009-step-029-wp-015-impl`（自 c30eac9 拉出） |
| worktree | `…/ds/A13-python/worktrees/DS-0009`（自建，未复用 DS-0005/DS-0008 或其他角色） |
| Python / uv | 3.14.5 / 0.11.20 |
| 测试栈 | pytest 9.2.0、ruff 0.17.8、mypy、alembic |
| DB 栈 | SQLAlchemy 2.1.10、psycopg 3.3.10 |
| 真实环境 | PostgreSQL 16.14 `localhost:5432`（实测可达）；Redis `localhost:6379`（本轮未涉及） |
| 隔离库 | `s01_migration_test`（`INDUSTRIAL_TEST_PG_URL`/`INDUSTRIAL_DATABASE_URL` 同指） |

环境漂移说明（非产品缺陷）：仓库文档旧值 54329/6399 未监听，实测为 5432/6379；执行统一设 `UV_NO_SYNC=1`、`PYTHONUTF8=1`。

## 2. 改动清单

| 路径 | 变更 | 归属轨 / 对应 Case |
|---|---|---|
| `src/industrial_ai/platform/resources/contracts.py` | 改 | 契约：新增 `QuotaLevel` 层级枚举、`QuotaPolicy` 层级 scope 字段、`PriceRevision.expires_at/provider`、预留/回执 `trace_id/level`、`Money` 有限金额与币种校验 |
| `src/industrial_ai/platform/resources/quota.py` | 新增 | 限流/并发/配额：`SlidingWindowRateLimiter`、`ConcurrencyLimiter`、`QuotaGovernor` |
| `src/industrial_ai/platform/resources/budget.py` | 改 | 额度/预占/结算/释放/未知：`PriceRegistry` fail-closed（有效期）、`BudgetService` 根账本恒等式 + 父划拨 + 关联 ID |
| `src/industrial_ai/platform/resources/ledger.py` | 新增 | 真实 PG 账本：`BudgetLedgerRepository`（行级条件更新/幂等回执）、`PgBudgetService` |
| `src/industrial_ai/platform/resources/__init__.py` | 改 | 导出新公开符号 |
| `tests/unit/test_budget.py` | 改 | OFFLINE · TC-015-POS / TC-015-NEG / M02-FUNC / M02-EDGE |
| `tests/integration/test_wp015_ledger.py` | 新增 | INTEGRATION · TC-015-INTEGRATION-1（真实 PG） |
| `evidence/step-029-wp-015-implementation.md` | 新增 | 本证据 |

未改 `specs/**`、`execution/**`、`migrations/**`、`src/industrial_ai/contracts/**`、`pyproject.toml`、`uv.lock`、`tests/conftest.py`、`tests/integration/test_s02_platform.py`、WP-013/WP-014 任何文件；未改 LEDGER/HANDOFF。

## 3. 命令与退出码

| 命令 | 退出码 | 结果 |
|---|---:|---|
| `uv sync --frozen` | 0 | 建 .venv（Python 3.14.5），锁文件未改写 |
| `uv run alembic upgrade head` | 0 | 已在 head（PostgresqlImpl，事务 DDL） |
| `uv run pytest tests/unit -q` | 0 | **147 passed**, 1 warning |
| `uv run pytest tests/security -q -m security` | 0 | **8 passed** |
| `uv run pytest tests/integration -q -m integration` | 0 | **29 passed**, 1 warning |
| `uv run ruff check src tests tools` | 0 | All checks passed（首跑 1 处 import 排序 → 已修正） |
| `uv run mypy` | 0 | Success: 42 source files, 0 issues |
| `uv run python tools/check_comments.py` | 0 | PASS |
| `uv run python tools/check_architecture.py` | 0 | PASS |
| `uv run python tools/check_secrets.py` | 0 | PASS（未发现硬编码密钥） |
| `uv run python tools/validate_starter.py --self-test` | 0 | 4 负例通过；静态包 PASS（modules=27/…/cases=368/gates=17） |
| `git status --porcelain` | 0 | 仅本 WP 可写域 7 个文件（4 改 3 新） |
| `git diff c30eac9 --stat -- specs execution PACKAGE_MANIFEST.sha256 pyproject.toml uv.lock` | — | **空**（冻结文件与锁零改动） |

执行口径：`uv run alembic upgrade head` 与 `pytest tests/integration` 设置 PG/Redis 隔离库环境变量；`pytest tests/unit` 与 `pytest tests/security` 保持离线（不设 `INDUSTRIAL_DATABASE_URL`，否则 `test_settings.py` 的 test 环境默认值断言会误判）。集成测试每条用例使用独立 `uuid4`（含幂等键），避免在持久隔离库 `s01_migration_test` 上跨轮冲突。

## 4. Case ↔ 测试映射

### TC-015-POS（OFFLINE）→ PASS
`tests/unit/test_budget.py`：`test_reserve_and_settle_real_cost`、`test_release_unused_reservation`、`test_child_carve_within_parent_allowed`、`test_ledger_balance_after_settle`、`test_ledger_balance_after_release`、`test_price_revision_validation`、`test_sliding_window_rate_limit`、`test_concurrency_limit` 等。

### TC-015-NEG（OFFLINE）→ PASS
`test_child_carve_beyond_parent_denied`、`test_unknown_price_refuses_paid_call`、`test_unknown_charge_goes_pending_not_zero`、`test_settle_after_release_denied`、`test_currency_mismatch_denied`、`test_root_budget_not_exceeded`、`test_settle_over_reserved_denied`、`test_price_expired_fail_closed`、`test_price_not_yet_effective_fail_closed`、`test_currency_mismatch_root_budget_denied`、`test_reserve_rate_limited_via_service`、`test_correlation_id_in_error_details`、`test_error_message_contains_no_secret` 等。

### TC-015-INTEGRATION-1（INTEGRATION，真实 PG）→ PASS
`tests/integration/test_wp015_ledger.py`：`test_atomic_concurrent_reserve_no_overrun`（8 路并发预占精确 5 成功）、`test_settle_idempotent_no_double_charge`、`test_release_returns_available`、`test_pending_retains_reserved_not_zero`、`test_pg_service_child_carve_and_settle_balance`、`test_pg_service_duplicate_receipt_no_double_charge`、`test_pg_service_unknown_pending_retains_reserved`、`test_pg_service_reserve_over_budget_denied`。

### M02-FUNC（CONTRACT）→ PASS
覆盖「租户/项目/Agent/根任务/节点/模型分层限额；事务原子预占最坏输入输出费用和 Token、调用数及并发；实际响应结算、释放余额、未知收费保留 pending、避免重复扣款；子任务预算从父预留划拨；按提供商与路由价格版本记录币种/Decimal、价格未知不自动调用付费 API」——见 §5 映射。

### M02-EDGE（CONTRACT）→ PASS
覆盖「并发抢占额度不可超额；流中断/超时未知计费进入对账；重复 receipt 不重复结算；父子合计不超过根预算；降级不跨审批边界」——见 §5 映射。

## 5. 逐条 WP-015 要求 ↔ 测试映射

| # | 要求 | 实现位置 | 测试 |
|---|---|---|---|
| 1 | 额度层级（租户/项目/Agent/根任务/节点/模型） | `contracts.QuotaLevel`、`QuotaPolicy` scope 字段、`BudgetReservation.level/parent_reservation_id` | `test_child_carve_*`、`test_root_budget_not_exceeded`、`test_pg_service_child_carve_and_settle_balance` |
| 2 | 事务原子预占（最坏费用/Token/调用数/并发；禁止先读后写） | `ledger.BudgetLedgerRepository.reserve`（PG 行级条件更新）；`BudgetService` 进程锁 | `test_atomic_concurrent_reserve_no_overrun`、`test_pg_service_reserve_over_budget_denied` |
| 3 | 结算/释放/未知（按实际结算、释放未用、重复 receipt 幂等、PENDING 对账、不伪造零） | `BudgetService.settle/settle_unknown/release`、`ledger` 幂等回执 | `test_ledger_balance_after_settle/release`、`test_settle_idempotent_no_double_charge`、`test_unknown_pending_keeps_reserved_not_zero`、`test_pending_retains_reserved_not_zero` |
| 4 | 限流/配额/并发（速率、并发语义、可测试拒绝/等待） | `quota.SlidingWindowRateLimiter/ConcurrencyLimiter/QuotaGovernor` | `test_sliding_window_rate_limit`、`test_concurrency_limit`、`test_reserve_rate_limited_via_service` |
| 5 | 价格版本（币种/Decimal、未知/过期/不适用 fail-closed） | `budget.PriceRegistry`（effective_at/expires_at 过滤） | `test_unknown_price_refuses_paid_call`、`test_price_expired_fail_closed`、`test_price_not_yet_effective_fail_closed`、`test_currency_mismatch_root_budget_denied` |
| 6 | 审计与错误（统一 TypedError、可重试性 + 关联 ID、无 secret） | `DomainError` + `details.correlation_id`；错误消息脱敏 | `test_correlation_id_in_error_details`、`test_error_message_contains_no_secret` |
| 7 | 测试（unit/contract/integration，确定性时钟/显式注入） | `tests/unit/test_budget.py`、`tests/integration/test_wp015_ledger.py` | 全部用例使用 `FrozenClock`/注入，不依赖运行时刻 |
| 8 | 真实输入边界（IN01/IN02 等 NOT_PROVIDED） | — | 见 §7 BLOCKED；仅虚构 fixture，未发起真实付费调用 |

## 6. 设计决策（与冻结迁移保持一致，不另造重复真源）

- 未新增迁移：沿用迁移 0003 既有 `budget_ledger`（根账本聚合行，`available/reserved` BigInteger minor）与 `usage_receipt`（`idempotency_key` 唯一）为权威真源。逐预留状态（父划拨/结算/释放/未知）承载于应用层预留索引；聚合超额与幂等由 PG 行级锁与唯一索引权威保证。
- `quota_policy`/`price_revision`/`budget_reservation`/`usage_reconciliation` 等表在本轮不建（属共享面 `migrations/**` 冻结/需 A01 裁定所有权），配额策略与价格版本以应用层注册表/契约对象承载；其权威持久化与版本不可变归 M04（WP-018）或后续授权迁移。
- 金额一律 Decimal；PG 侧 minor scale=1e6，超出 6 位小数 `to_minor` fail-closed，禁止 float 舍入误差。

## 7. 缺陷与 BLOCKED

- **BLOCKED（真实轨）**：`IN01`（Java 身份 issuer）、`IN02`（模型 provider/真实预算）当前均 `NOT_PROVIDED`。涉及真实付费 API、真实预算/供应商账务的 MODEL/E2E 轨一律 BLOCKED，本轮仅本地虚构 fixture，不伪造企业方法/评分/数据/审批，不发起真实付费调用。
- **缺陷**：无未关闭阻断缺陷。自检过程中发现的实现问题（settle SQL 占位符冲突、限流/并发边界、价格失效过滤）已就地修复并复测通过。

## 8. 冻结文件零改动核对

`git diff c30eac9 --stat -- specs execution PACKAGE_MANIFEST.sha256 pyproject.toml uv.lock` → 空；`git status --porcelain` 仅 7 个 WP-015 可写域文件；未触碰 `master`、未 push/merge/rebase、未改 DS-0008 域。

## 9. 自检结论

实施完整、全部门禁真实通过、失败路径有界、冻结文件零改动。**自检完成不等于验收**：STEP-029 建议 `IMPLEMENTED`，最终由 A10·DS 数据库架构复核、A01·DS 裁定；STEP-030（VERIFY）的工程通过结论亦待 A10/A01 依本证据与 CASE 逐项裁定后写入 LEDGER。
