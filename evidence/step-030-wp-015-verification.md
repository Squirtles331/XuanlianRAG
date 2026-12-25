# DS-0011｜STEP-030 WP-015 额度与计费 验证

- 执行者：A16·DS 自动化测试
- 派发：A02·DS 项目管理（依 A01·DS 本轮补充指令，任务 DS-0011，自 DS-0003 计划线 W3 派生）
- 复核角色：A04·DS 发布验收（交付后由 A01/A02 安排独立复核）
- 时间：2026-12-24（UTC+08:00）
- **结论先行：建议 STEP-030 state = FAIL**（M02-FUNC / M02-EDGE 未满足冻结契约 06 的权威持久化与逐预留对账要求，保留 5 项失败断言；TC-015-POS/NEG/INTEGRATION-1 工程轨通过。缺陷交 A03/A13，权威表补迁移需 A01 裁定。自检通过不等于验收。）

## 1. 环境指纹

| 项 | 值 |
|---|---|
| 基线（WP-015 实施分支） | `feat/ds-DS-0009-step-029-wp-015-impl` @ `691e9b6066f28420096775f1468788389a56be4a`（父 c30eac9） |
| 工作分支 | `feat/ds-DS-0011-step-030-wp-015-verify`（自 691e9b6 拉出） |
| worktree | `…/ds/A16-automation-qa/worktrees/DS-0011`（自建，未复用 DS-0004/DS-0005，未触碰 A13 及其他角色 worktree） |
| Python / uv | 3.14.5 / 0.11.20 |
| 测试栈 | pytest 9.2.0、ruff 0.17.8、mypy、alembic |
| 真实环境 | PostgreSQL 16.14 `localhost:5432`（实测可达）；Redis `localhost:6379`（实测可达） |
| 隔离库 | `s01_migration_test`（`INDUSTRIAL_TEST_PG_URL`/`INDUSTRIAL_DATABASE_URL` 同指） |

环境漂移（非产品缺陷）：仓库文档旧值 54329/6399 未监听，实测为 5432/6379；执行统一设 `UV_NO_SYNC=1`、`PYTHONUTF8=1`。

## 2. 改动清单（DS-0011 独占可写域，仅新增）

| 路径 | 变更 | 轨 / 对应 Case |
|---|---|---|
| `tests/unit/test_wp015_verify.py` | 新增（25 项） | OFFLINE · TC-015-POS / TC-015-NEG（含 2 项缺陷保留失败断言 DEF-004/DEF-005） |
| `tests/contract/test_wp015_contract.py` | 新增（12 项） | CONTRACT · M02-FUNC / M02-EDGE |
| `tests/integration/test_wp015_verify.py` | 新增（10 项） | INTEGRATION · TC-015-INTEGRATION-1（含 3 项缺陷保留失败断言 DEF-001/DEF-002/DEF-003） |
| `evidence/step-030-wp-015-verification.md` | 新增 | 本证据 |

未改任何 `src/**` 业务实现；未改 `specs/**`、`execution/**`、`migrations/**`、`src/industrial_ai/contracts/**`、`pyproject.toml`、`uv.lock`、`tests/conftest.py`、`tests/integration/test_s02_platform.py`、`tests/unit/test_budget.py`、`tests/integration/test_wp015_ledger.py`；未触碰 WP-014/DS-0010 域（`src/industrial_ai/platform/security/**`、`tests/unit/test_egress.py`、`tests/**/test_wp014_*` 等）。未改 LEDGER/HANDOFF。

## 3. 命令与退出码（真实执行，输出已脱敏）

| 命令 | 退出码 | 结果 |
|---|---:|---|
| `uv sync --frozen` | 0 | 建 .venv（Python 3.14.5），锁未改写 |
| `uv run alembic upgrade head` | 0 | 已在 head（PostgresqlImpl，事务 DDL） |
| `uv run pytest tests/unit -q` | 1 | **170 passed, 2 failed**（2 失败均为缺陷保留断言） |
| `uv run pytest tests/security -q -m security` | 0 | **8 passed** |
| `uv run pytest tests/contract -q` | 0 | **12 passed** |
| `uv run pytest tests/integration -q -m integration` | 1 | **36 passed, 3 failed**（3 失败均为缺陷保留断言） |
| `uv run ruff check src tests tools` | 0 | All checks passed |
| `uv run mypy` | 0 | Success: 42 source files, 0 issues |
| `uv run python tools/check_comments.py` | 0 | PASS |
| `uv run python tools/check_architecture.py` | 0 | PASS |
| `uv run python tools/check_secrets.py` | 0 | PASS |
| `uv run python tools/validate_starter.py --self-test` | 0 | 4 负例通过；静态 PASS（modules=27/gates=17/cases=368） |
| `git status --porcelain` | 0 | 仅 3 个新增可写域文件 |
| `git diff 691e9b6 --stat -- specs execution PACKAGE_MANIFEST.sha256 pyproject.toml uv.lock` | — | **空**（冻结文件与锁零改动） |

执行口径：`alembic` 与 `pytest tests/integration` 设置 PG/Redis 隔离库环境变量；`pytest tests/unit`/`tests/security`/`tests/contract` 保持离线（不设 `INDUSTRIAL_DATABASE_URL`，避免 `test_settings.py` test 环境默认值断言误判）。集成测试每条用例使用独立 `uuid4`，避免跨轮污染，不执行破坏性 DB 操作。

**通过/失败/跳过计数汇总**：231 项执行，0 跳过，**5 失败（均为 `test_defect_*` 缺陷保留断言）**，其余 226 通过。5 项失败非环境问题、非既有用例回归，而是对冻结契约缺失项的故意保留断言（见 §6 缺陷清单）。

## 4. Case ↔ 测试映射与逐 Case 判定

### TC-015-POS（OFFLINE）→ PASS
`tests/unit/test_wp015_verify.py` 正向断言：`test_root_budget_not_exceeded_exact_then_over`、`test_ledger_balance_identity_across_lifecycle`、`test_release_returns_full_available`、`test_child_carve_multi_level_total_within_root`、`test_quota_levels_resolution_wired`、`test_concurrency_slot_released_on_failed_reserve`、`test_price_highest_effective_revision_used`、`test_money_rejects_non_finite`、`test_money_currency_normalized_and_add_mismatch`。核心正向（根预算不超限、账本平衡、价格版本 fail-closed、限流/并发/配额、多级划拨）全部通过；「分层限额」仅 TENANT 层预算 + 各级限流/并发接入，项目/节点层预算上限缺口见 DEF-005。

### TC-015-NEG（OFFLINE）→ PASS（场景级）
`tests/unit/test_wp015_verify.py` 反例断言：`test_duplicate_receipt_idempotent_no_double_settle`、`test_settle_over_reserved_rejected`、`test_settle_after_release_rejected`、`test_release_after_settle_rejected`、`test_unknown_charge_pending_not_zero_and_release_denied`、`test_child_carve_beyond_parent_denied`、`test_child_carve_parent_missing_denied`、`test_child_carve_parent_terminal_denied`、`test_child_carve_cross_currency_denied`、`test_unknown_price_refuses_paid_call`、`test_price_expired_fail_closed`、`test_price_not_effective_fail_closed`、`test_sliding_window_recovery_frozen_clock`、`test_error_correlation_id_retryable_no_secret`。场景反例（并发超额、重复 receipt、子预算、超时未知费、价格失效、错误可诊断）均正确拒绝；跨租户子划拨未拒见 DEF-004（相关隔离缺陷）。

### TC-015-INTEGRATION-1（INTEGRATION，真实 PG）→ PASS（单进程聚合层）
`tests/integration/test_wp015_verify.py`：`test_atomic_concurrent_reserve_exact_no_oversell`（8 路并发精确 5 成功）、`test_concurrent_reserve_over_by_one_minor_rejected`（超额 1 minor 拒绝、无负数）、`test_duplicate_receipt_idempotent_no_double_charge`、`test_child_carve_settle_release_balance`、`test_unknown_pending_retains_reserved_not_zero`、`test_release_returns_available`、`test_reserve_over_budget_denied`。真实 PG 上「根预算不超限、账本平衡、未知不伪造零、并发原子、幂等、父划拨」全部验证通过。逐预留持久化/逐预留对账缺口见 DEF-002/DEF-003（权威层，归 M02-FUNC/EDGE）。

### M02-FUNC（CONTRACT）→ FAIL
`tests/contract/test_wp015_contract.py` 契约字段/状态机/错误结构通过（`test_quota_policy_field_constraints`、`test_money_frozen_and_add_same_currency`、`test_price_revision_field_constraints`、`test_reservation_status_state_machine_terminal_guards`、`test_contract_default_ids_unique`、`test_error_typed_retryable_classification`、`test_error_problem_no_secret_no_stack`）。**但「状态和权威归属正确」与「按提供商与路由价格版本记录币种/Decimal」未满足**：`budget_reservation`/`price_revision`/`quota_policy` 未按 06 建权威表，价格版本与逐预留状态仅应用层内存（DEF-001/DEF-002）。→ FAIL。

### M02-EDGE（CONTRACT）→ FAIL
`tests/contract/test_wp015_contract.py` 反例通过（`test_edge_concurrent_reserve_no_overrun_offline`、`test_edge_unknown_charge_reconciliation_keeps_reserved`、`test_edge_duplicate_receipt_no_double_settle`、`test_edge_parent_child_total_within_root`、`test_edge_unknown_price_fail_closed_no_paid_call`）。**但「流中断/超时未知计费进入对账」非逐预留**（整根账本置 pending，DEF-003），且跨租户子划拨未拒（DEF-004，违反 06 同租户关系）。→ FAIL。

## 5. 对 A13 设计决策的独立核验（不替实现补理由）

A13 声明（evidence/step-029-wp-015-implementation.md §6）：未新增迁移，沿用 0003 的 `budget_ledger`（聚合）+`usage_receipt`；逐预留状态承载于应用层索引；`quota_policy`/`price_revision`/`budget_reservation`/`usage_reconciliation` 未建表，配额策略与价格版本以应用层注册表承载，权威持久化归 M04 或后续迁移。

独立判断结论：**该决策与冻结 `specs/contracts/06_DATA_CONSISTENCY.md` 冲突**。06 明确将 `resources M02` 权威实体列为 `quota_policy/revision、budget_reservation、usage_receipt、price_revision、usage_reconciliation`，并要求「每个 revision 不可变、权威事务内写业务数据与版本」。M02-R01 要求「按提供商与路由价格版本记录币种/Decimal」「子任务预算从父预留划拨」；M02-R02 要求「流中断/超时未知计费进入对账」。逐预留状态/价格版本/配额策略以应用层内存承载，**不满足权威持久化、重启后状态、价格版本不可变、逐预留对账**四类冻结要求，仅「单进程/应用层内存」部分路径满足。据此如实列为缺陷（§6），不以其说明代替冻结要求。

各子项判定：

| 冻结要求 | 是否真实满足 | 依据 |
|---|---|---|
| 事务原子预占/扣减（根级） | ✅ 满足（真实 PG 行级条件更新） | `BudgetLedgerRepository.reserve` 单条 `UPDATE ... AND available_minor>=:a`，8 路并发精确 5 成功 |
| 幂等（重复 receipt 不重复扣款） | ✅ 满足（`usage_receipt.idempotency_key` 唯一索引） | 集成复测 IDEMPOTENT，spent 不重复累计 |
| 未知 PENDING 对账 | ⚠️ 部分（保留 reserved 不归零 ✅；逐预留对账 ❌） | `mark_pending` 置整根账本 pending，无 `usage_reconciliation` 逐预留记录 |
| 父子划拨 | ⚠️ 部分（单进程 ✅；跨实例/重启 ❌） | 划拨依赖 `PgBudgetService._reservations` 进程内索引 |
| 重启后状态 | ❌ 不满足 | 预留对象不落库，新实例 `settle` 抛「预留不存在」 |
| 价格版本不可变 | ❌ 不满足 | `PriceRegistry` 内存注册表，无持久化/CAS |
| 价格未知不自动调用付费 API | ✅ 满足（fail-closed PRICE_UNKNOWN） | 离线+集成均验证 |

## 6. 缺陷清单（保留失败断言，不 xfail/skip，不修改 src/**）

| ID | 严重度 | 现象 | 冻结依据 | 保留失败断言 |
|---|---|---|---|---|
| DEF-001 | 高 | 冻结权威表 `budget_reservation`/`quota_policy`/`price_revision`/`usage_reconciliation` 未建（迁移 0003 仅 `budget_ledger`+`usage_receipt`） | 06 resources M02 权威实体基线 | `test_defect_authoritative_tables_exist` |
| DEF-002 | 高 | 逐预留状态仅进程内 dict，重启/跨实例后预留无法定位/结算，而 `budget_ledger.reserved` 已占用无法回收 | 06（budget_reservation 权威）、M02-R01（父预留划拨） | `test_defect_reservation_survives_restart` |
| DEF-003 | 高 | 未知计费按整根账本置 `pending`（非逐预留），一条预留未知后同根其他预留无法 reserve/settle/release | 06（usage_reconciliation）、M02-R02（未知进入对账） | `test_defect_unknown_pending_is_per_reservation` |
| DEF-004 | 中 | 跨租户子划拨未拒绝（未校验 `parent.tenant_id == 子 tenant_id`） | 06（关系必须同租户） | `test_defect_cross_tenant_child_carve_rejected` |
| DEF-005 | 中 | 分层限额仅 TENANT 层根预算生效，项目/Agent/节点/模型层 `max_root_budget` 未接入（`reserve` 无 scope 入参） | M02-R01（分层限额） | `test_defect_project_level_budget_not_enforced` |

观察项（未保留失败断言，如实列缺口，不夸大）：
- OBS-1：限流（`SlidingWindowRateLimiter`）/并发（`ConcurrencyLimiter`）为进程内内存实现，非 Redis/PG 权威；多进程/多实例/重启下不成立。05 允许「速率限制滑窗/令牌桶可用 Redis，权威配额 PG」，当前两者皆无。
- OBS-2：`reserve` 的 `call_count` 仅记录、未按调用数缩放预占费用/Token（「预占…调用数及并发」仅存值不放大费用）。
- OBS-3：「降级不跨审批边界」在本模块无显式降级逻辑；以价格未知/过期 fail-closed（PRICE_UNKNOWN 不自动调用付费 API）作为最接近语义并已验证，完整审批边界降级属 M03/M04 范围。

## 7. BLOCKED

- `IN01`（Java 身份 issuer）、`IN02`（模型 provider/真实预算）均 `NOT_PROVIDED`。涉及真实付费 API、真实模型调用、真实预算/供应商账务联调的 MODEL/E2E 轨一律 **BLOCKED**，本轮仅本地虚构 fixture，不伪造企业方法/评分/数据/审批，不发起真实付费调用，不以工程轨结果冒充 MODEL/E2E 轨通过。
- WP-015 路径（预算/配额/限流为进程内 + PG）未依赖 Redis，不假称 Redis 已覆盖 WP-015 路径；`test_redis_broker.py` 等 Redis 回归真实通过（含于 36 passed）。

## 8. 冻结文件零改动核对

`git diff 691e9b6 --stat -- specs execution PACKAGE_MANIFEST.sha256 pyproject.toml uv.lock` → 空；`git status --porcelain` 仅 3 个新增可写域文件；未 push/merge/rebase、未改 `master`、未改 origin 配置、未触碰 DS-0010/WP-014 域及其他角色 worktree。

## 9. 自检结论

TC-015-POS / TC-015-NEG / TC-015-INTEGRATION-1 工程轨通过（含真实 PG/Redis 集成），全部门禁（ruff/mypy/注释/架构/密钥/静态校验）真实通过，冻结文件零改动。但 M02-FUNC / M02-EDGE 因冻结契约 06 权威持久化与逐预留对账未满足而 FAIL，保留 5 项失败断言。**建议 STEP-030 state = FAIL**：缺陷 DEF-001~005 转 A03/A13 整改（权威表补迁移需 A01 裁定 ownership 后落 `budget_reservation`/`quota_policy`/`price_revision`/`usage_reconciliation`）；复测后由 A04 独立复核，A01 裁定写入 LEDGER。
