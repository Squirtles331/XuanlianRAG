# DS-0017｜STEP-030 WP-015 额度与计费 第2轮整改后复验

- 执行者：A16·DS 自动化测试
- 派发：A02·DS 项目管理（依 A01·DS 本轮补充指令，任务 DS-0017）
- 复核角色：A04·DS 发布验收（复验绿后由 A01/A02 另派再验收，含迁移契约核验）
- 时间：2026-12-25（UTC+08:00，实测 01:11）
- **结论先行：复验绿。建议 STEP-030 state = ENGINEERING_PASS**（原 5 项 `test_defect_*` 全 PASS；BLK-M02-001 部分唯一索引真实 PG 生效实测通过；BLK-M02-002 单事务/崩溃一致性核验通过；迁移 0004 单 head/仅 ADD/往返可逆、既有表数据零变更；四轨 + 静态门禁全绿）。IN01/IN02 NOT_PROVIDED 仍标 **BLOCKED**（真实外部验证独立轨，不在本轮复验扩围）；OBS-2 仍待 A01 裁定。复验 ≠ 验收，最终由 A04 独立复核（含迁移契约核验）。

## 1. 环境指纹

| 项 | 值 |
|---|---|
| 基线分支 | `feat/ds-DS-0014-step-030-wp-015-remediation-r1` |
| 基线 commit | `b0c306438238d9da873407657443668330b26340`（父 `e7fc54d`，含 e7fc54d/2fd0f25/db46350/691e9b6） |
| 工作分支 | `feat/ds-DS-0017-step-030-wp-015-reverify-r2`（自 b0c3064 拉出） |
| worktree | `…/ds/A16-automation-qa/worktrees/DS-0017`（自建隔离，未复用/修改 DS-0004/0005/0010/0011/0015，未触碰 A13 DS-0014 及其他角色 worktree） |
| Python / uv | 3.14.5 / 0.11.20 |
| 测试栈 | pytest 9.2.0、ruff 0.17.8、mypy（42 源文件）、alembic |
| 真实环境 | PostgreSQL 16.14 `localhost:5432`（实测可达，`SELECT version()`）；Redis `localhost:6379`（端口可达） |
| 隔离库 | `s01_migration_test`（`INDUSTRIAL_TEST_PG_URL` 与 `INDUSTRIAL_DATABASE_URL` 同指 `postgresql+psycopg://postgres@localhost:5432/s01_migration_test`） |

环境漂移（非产品缺陷）：仓库文档旧值 54329/6399 未监听，实测为 5432/6379；执行统一设 `UV_NO_SYNC=1`、`PYTHONUTF8=1`，`uv sync --frozen` 建 .venv 未改写 `uv.lock`。

## 2. 改动清单（DS-0017 独占可写域，仅新增）

| 路径 | 变更 | 轨 / 对应 Case |
|---|---|---|
| `tests/integration/test_wp015_migration_r2_verify.py` | 新增（8 项） | INTEGRATION · BLK-M02-001 部分唯一索引生效实测（6 level 参数化 + 跨 level + NULL scope） |
| `tests/integration/test_wp015_ledger_r2_fault.py` | 新增（4 项） | INTEGRATION · BLK-M02-002 单事务故障注入（3 故障点 + 正常路径守恒/幂等） |
| `evidence/step-030-wp-015-reverification-r2.md` | 新增 | 本证据 |

未改任何 `src/**`、`migrations/**`、`tests/integration/test_wp015_ledger.py`、`tests/unit/test_wp015_verify.py`、`tests/contract/test_wp015_contract.py`、`tests/integration/test_wp015_verify.py` 的缺陷断言；未改 `specs/**`、`execution/**`、`pyproject.toml`、`uv.lock`、`PACKAGE_MANIFEST.sha256`、`execution/LEDGER.json`、`execution/HANDOFF.md`。新增测试均为中文多行 Docstring、确定性时钟（FrozenClock）、无 skip/xfail。

## 3. 命令与退出码（真实执行，输出已脱敏）

| 命令 | 退出码 | 结果 |
|---|---:|---|
| `uv sync --frozen` | 0 | 建 .venv（Python 3.14.5），锁未改写 |
| `git diff db46350..b0c3064 -- tests/unit/test_wp015_verify.py tests/contract/test_wp015_contract.py tests/integration/test_wp015_verify.py` | 0 | **空**（5 项缺陷断言原样保留，未削弱） |
| `uv run pytest tests/unit/test_wp015_verify.py -k 'test_defect_' -q` | 0 | **2 passed**（DEF-004/DEF-005） |
| `uv run pytest tests/integration/test_wp015_verify.py -k 'test_defect_' -m integration -q` | 0 | **3 passed**（DEF-001/DEF-002/DEF-003） |
| `uv run pytest tests/unit -q` | 0 | **176 passed** |
| `uv run pytest tests/security -q -m security` | 0 | **8 passed** |
| `uv run pytest tests/contract -q` | 0 | **12 passed** |
| `uv run pytest tests/integration -q -m integration` | 0 | **53 passed**（原 41 = 39 + A13 2 崩溃；本轮新增 12） |
| `uv run pytest tests/integration/test_wp015_ledger.py -k 'test_crash_consistency' -m integration -q` | 0 | **2 passed**（A13 崩溃一致性测试） |
| `uv run alembic heads` / `uv run alembic history` | 0 | 单 `0004 (head)`，线性 0001→0002→0003→0004 |
| `uv run alembic downgrade 0003` | 0 | 仅拆 4 张 M02 新表 + 新索引（PostgresqlImpl，事务 DDL） |
| `uv run alembic upgrade head` | 0 | 重建 4 表 + 新索引，`0003 -> 0004` |
| `uv run ruff check src tests tools migrations` | 0 | All checks passed |
| `uv run mypy` | 0 | Success: no issues found in 42 source files |
| `uv run python tools/check_comments.py` | 0 | PASS |
| `uv run python tools/check_architecture.py` | 0 | PASS（domain 纯净/无 ORM/分层 PEP649） |
| `uv run python tools/check_secrets.py` | 0 | PASS（无硬编码密钥） |
| `uv run python tools/validate_starter.py --self-test` | 0 | 4 负例通过；静态 PASS（modules=27/gates=17/cases=368） |
| `git status --porcelain` | 0 | 仅 3 个新增可写域文件（2 测试 + 1 证据） |
| `git diff c30eac9..b0c3064 -- specs execution PACKAGE_MANIFEST.sha256 pyproject.toml uv.lock` | — | **空**（冻结文件与锁零改动） |

执行口径：`alembic` 与 `pytest tests/integration` 设置 PG 隔离库环境变量；`pytest tests/unit`/`tests/security`/`tests/contract` 保持离线（不设 PG 环境变量，避免 `test_settings` test 环境默认值断言误判）。迁移往返/故障注入仅在隔离库 `s01_migration_test`，未触碰真实/生产库；无真实外发/付费调用。

## 4. A. 原 5 项 `test_defect_*` 原样保留并转绿

`git diff db46350..b0c3064` 三个既有验证文件为空，5 项缺陷断言原样存在（未删/跳/xfail/弱化）。逐项运行结果：

| 缺陷 | 测试 | 轨 | 结果 |
|---|---|---|---|
| DEF-004 | `test_defect_cross_tenant_child_carve_rejected` | unit | **PASS**（跨租户子划拨已拒绝） |
| DEF-005 | `test_defect_project_level_budget_not_enforced` | unit | **PASS**（项目层预算上限已接入） |
| DEF-001 | `test_defect_authoritative_tables_exist` | integration | **PASS**（4 张权威表已建） |
| DEF-002 | `test_defect_reservation_survives_restart` | integration | **PASS**（重启后新实例可结算，逐预留持久化） |
| DEF-003 | `test_defect_unknown_pending_is_per_reservation` | integration | **PASS**（逐预留 PENDING，不阻塞同根其它预留） |

合计 `5 passed, 0 failed, 0 skipped`。A13 对 `tests/integration/test_wp015_ledger.py` 的变更（新增 2 崩溃一致性测试、原 `test_pending` 适配）未削弱原断言。

## 5. B. BLK-M02-001 唯一索引生效实测（真实 PG）

### 5.1 迁移文件核对（`migrations/versions/0004_authoritative_resources_m02.py`）

- `revision="0004"`、`down_revision="0003"`；`alembic heads` 单 `0004`，无多 head。
- `upgrade()` 仅 `create_table` 4 表（budget_reservation / quota_policy / price_revision / usage_reconciliation）+ `create_index`，无既有表 ALTER/DROP。
- 实际索引（`pg_indexes` / SQLAlchemy inspector 实测，downgrade→upgrade 后）：

| 索引名 | 唯一 | 列 | WHERE（实测） |
|---|---|---|---|
| `ix_quota_policy_scope` | 否 | tenant_id, level, project_id, agent_id, root_run_id, model_profile_id, node_id, revision | 无（非唯一复合查询索引） |
| `ux_quota_policy_tenant` | 是 | tenant_id, revision | `level = 'tenant'` |
| `ux_quota_policy_project` | 是 | tenant_id, project_id, revision | `level = 'project' AND project_id IS NOT NULL` |
| `ux_quota_policy_agent` | 是 | tenant_id, agent_id, revision | `level = 'agent' AND agent_id IS NOT NULL` |
| `ux_quota_policy_root_task` | 是 | tenant_id, root_run_id, revision | `level = 'root_task' AND root_run_id IS NOT NULL` |
| `ux_quota_policy_node` | 是 | tenant_id, node_id, revision | `level = 'node' AND node_id IS NOT NULL` |
| `ux_quota_policy_model` | 是 | tenant_id, model_profile_id, revision | `level = 'model' AND model_profile_id IS NOT NULL` |

与 A10/A04 方案一致；旧 `ux_quota_policy_scope`（失效唯一索引）不再存在，`pg_indexes` 仅 6 条唯一索引 + 1 条非唯一复合索引 + 主键。

### 5.2 逐 level 插入实测（`tests/integration/test_wp015_migration_r2_verify.py`，8 passed）

六个 level（tenant/project/agent/root_task/node/model）均实测：同 scope + 同 revision 第二条 INSERT → `IntegrityError`（唯一冲突）；同 scope + 不同 revision → 允许；不同 scope + 同 revision → 允许（部分条件不误伤合法数据）。另核验：不同 level 同 tenant + 同 revision 互不冲突（分层唯一语义独立）；project 层 `project_id IS NULL` 不参与唯一约束（按 WHERE 口径如实记录，业务层应另行保证 scope 必填）。测试数据独立 uuid4、事务内回滚自清理。

## 6. C. BLK-M02-002 单事务 / 崩溃一致性（真实 PG）

### 6.1 读码核对（`src/industrial_ai/platform/resources/ledger.py`）

- `BudgetLedgerRepository.transaction()` 以 `self._engine.begin()` 提供单事务上下文；`_connection(conn)` 传入则复用、否则开新事务。
- `PgBudgetService` 四方法共享同一事务（各写入方法均传 `conn=`）：
  - `reserve`：父划拨（`update_reservation_reserved` 父递减）/根预占（`reserve` 账本递减）与子 `insert_reservation` 同事务；
  - `settle`：账本结算 + usage_receipt 幂等写入 + `update_reservation_status` 状态回写同事务；
  - `release`：账本释放 + 状态回写同事务；
  - `settle_unknown`：逐预留 `mark_reservation_pending`（转 pending + usage_reconciliation 行）同事务。
- 进程内缓存（`_reservations`/`_receipts`/`_settled_keys`）仅在事务提交后更新；异常回滚不更新缓存，缓存/权威一致。

### 6.2 重跑 A13 新增 2 条崩溃测试（`tests/integration/test_wp015_ledger.py`，2 passed）

- `test_crash_consistency_reserve_no_partial_commit`（reserve INSERT 主键冲突 → ledger.reserved 未发生、available 完整）。
- `test_crash_consistency_settle_no_partial_commit`（状态回写除零 → ledger reserved 仍 0.020、spent 仍 0）。

### 6.3 独立故障注入（`tests/integration/test_wp015_ledger_r2_fault.py`，4 passed，故障点异于 A13）

- 根预占：账本扣减后注入 PG 除零 → ledger 扣减回滚、逐预留未插入（`available=1_000_000`、`reserved=0`、`budget_reservation` 0 行）。
- 子划拨：父扣减后注入 PG 除零 → 父预留金额不变（0.020）、无子预留、账本 reserved 不变。
- 结算：回执写入后注入 PG 除零 → ledger 未结算、usage_receipt 未写入、状态仍 `reserved`（无部分提交）。
- 正常路径：父→子划拨 + 结算 + 重复回执幂等，父子守恒、`available+reserved+spent==20_000`。

## 7. D. 迁移 0004 可逆 + 冻结零改动

- `alembic heads` 单 `0004`；`downgrade 0003` 仅拆 `budget_reservation`/`quota_policy`/`price_revision`/`usage_reconciliation` 4 新表及新索引；`upgrade head` 重建 4 表 + 新索引。
- 既有 18 表数据零变更：`budget_ledger` 22 行（sha256 `1917cd28…`）与 `usage_receipt` 10 行（sha256 `2ffec669…`）在 downgrade→upgrade 前后完全一致。
- 四轨合计 249 passed（176 + 8 + 12 + 53），0 failed、0 skipped；静态门禁（ruff/mypy/check_comments/check_architecture/check_secrets/validate_starter --self-test）全 PASS。
- `git status --porcelain` 仅 3 个新增可写域文件；`git diff c30eac9..b0c3064 -- specs execution PACKAGE_MANIFEST.sha256 pyproject.toml uv.lock` 为空（冻结/锁零改动）。

## 8. 观察 / 阻塞

- IN01/IN02 NOT_PROVIDED → 仍标 **BLOCKED**（真实外部验证独立轨，缺授权/数据，不在本轮复验扩围）。
- OBS-2 仍待 A01 裁定，本轮未扩围。
- project/agent/root_task/node/model 层部分唯一索引对「缺 scope（NULL）」行不施加唯一约束（迁移 WHERE 显式 `… IS NOT NULL`），属设计口径；scope 必填需业务层保证，如实记录不伪造约束。

## 9. 自检结论

复验全部工程项真实执行并转绿，无伪造退出码/证据、无删/跳/弱化断言、无越界改动（src/migrations/既有测试/冻结文件零改动）。**建议 STEP-030 state = ENGINEERING_PASS**；最终判定与迁移契约核验由 A04 独立完成。
