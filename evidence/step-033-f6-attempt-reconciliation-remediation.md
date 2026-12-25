# STEP-033 / DS-0027：F6-DS0026-01 第 1 轮整改证据

- 主责：A13·DS；缺陷：F6-DS0026-01（STEP-032 FAIL，唯一开放缺陷）；轮次：1 / 3。
- 基线：`682ec9322d3e3db03a82d8cdde4a1996e0065285`（A16 DS-0026 分支头）。
- 分支：`fix/ds-DS-0027-f6-attempt-ledger`；worktree：`A13-python/worktrees/DS-0027`。
- 结论：整改完成，保留的 F6 两例真实 PG 由 `2 failed` 转 `2 passed`；四轨全绿；无新增缺陷，等待 A10 正式评审、A16 复验、A04 验收。未 merge、未 push、未改冻结台账。

## 1. 开工边界与运行环境

- 开工核查：`fix/ds-DS-0027-f6-attempt-ledger` 分支与 `worktrees/DS-0027` 均不存在；按任务唯一基线新建，`git rev-parse HEAD` 实测 `682ec9322d3e3db03a82d8cdde4a1996e0065285`。
- PostgreSQL：`localhost:5432`，新建独占库 `s01_migration_test_ds0027`；另建专属迁移往返空库 `s01_migration_test_ds0027_roundtrip`。开工查询 `pg_database` 仅有 `s01_migration_test/_ds0020/_ds0023/_ds0026`，没有使用共享库或 A16 的 `_ds0026`。
- Redis：`localhost:6379/15`（真实 Redis，PING=True）；因既有集成测试会 `flushdb()`，选用独占逻辑库 15，避免与 /0 上其他角色数据相互清除。未真实外发/付费；Provider 传输仍为既有 `httpx.MockTransport`。
- DS-0027 独立 `.venv`：最终由 `uv sync --offline --locked` 按既有 `uv.lock` 离线建立（93 包，Python 3.14.5）；建立前后 `uv.lock` SHA256 相同，未引入依赖。后续全部命令设 `UV_NO_SYNC=1`、`PYTHONUTF8=1`。unit/security/contract 不设 PG/Redis 变量，仅 alembic/integration 设 `INDUSTRIAL_TEST_PG_URL` / `INDUSTRIAL_DATABASE_URL`（隔离库）/ `INDUSTRIAL_TEST_REDIS_URL`。
- 命令日志保留于同工作区外 `A13-python/deliverables/DS-0027/logs/`；本证据记录命令、实际退出码、计数和关键输出。

## 2. 整改前基线复现（真实 PG `_ds0027`，0004）

- `uv run alembic upgrade head` → 退出 0，`0004 (head)`。
- `uv run pytest tests/integration/test_wp016_f6_attempt_reconciliation.py -q -m integration` → **退出 1，`2 failed`**：
  - 重试后成功：`gateway.attempt_records() attempt_no=[1, 2]`，audit `model_gateway.attempt` 2 条，`PgBudgetService.record_attempt callable=False`，诊断列 `[]`，`usage_reconciliation rows=0`。
  - 重试耗尽：`gateway.attempt_records() attempt_no=[1, 2]`，audit 2 条，`record_attempt callable=False`，`usage_reconciliation rows=0`。
- 该实测与 A16 `step-032-wp-016-verification.md` §6 及 `f6-first.log` 一致；未改 A16 测试或证据。

## 3. 修改文件与理由

| 文件 | 改动与理由 |
| --- | --- |
| `src/industrial_ai/platform/resources/budget.py` | 新增 `AttemptLedgerRecord` 只读模型、`normalize_attempt` 共用校验；内存 `BudgetService` 增加线程锁保护的 `_attempts`、`record_attempt(...)`、`list_attempts(...)`。纯追加，不改金额/状态/回执。 |
| `src/industrial_ai/platform/resources/ledger.py` | `BudgetLedgerRepository` 增加 `record_attempt(tenant_id, reservation_id, ordinal, outcome, recorded_at, conn=None)` 与 `load_attempts`；`PgBudgetService` 增加同签名的服务层 `record_attempt(...)`、`list_attempts(...)`，由服务层 `transaction()` 连接包裹两表写入。 |
| `src/industrial_ai/platform/resources/__init__.py` | 导出只读明细模型 `AttemptLedgerRecord`。 |
| `migrations/versions/0005_budget_attempt_reconciliation.py` | 新增 0005，仅新建 `budget_attempt` 明细表、索引、外键/唯一/CHECK 约束；不改 0001–0004 对象。 |
| `tests/unit/test_ds0027_attempt_ledger.py` | 新增内存服务离线测试（2 例）：ordinal/outcome/时间、先值幂等、账本与状态不变；非法入参/未知/跨租户 fail-closed。 |
| `tests/integration/test_ds0027_attempt_reconciliation.py` | 新增真实 PG 测试（4 例）：两表落账与可查、重复/跨租户/非法输入、明细冲突整体回滚、两实例并发同 ordinal 仅一行。 |
| `evidence/step-033-f6-attempt-reconciliation-remediation.md` | 本证据。 |

未修改 `model_gateway/**`、A16 `test_wp016_*`、`_wp016_m02_stack.py`、WP-013/014/015 既有测试、`specs/**`、`execution/**`、`pyproject.toml`、`uv.lock`、`0001–0004`、`step-032-*` 证据。

## 4. 账本口径与事务语义

### 4.1 两表一一对应（仅对“被放弃尝试”追加）

- 每次治理钩子调用的被放弃中间尝试（重试前 5xx/timeout/network 等）：
  1. `usage_reconciliation` 追加一行：`status='abandoned'`，`repair_key='attempt:<reservation_id>:<ordinal>'`，`source_cursor=NULL`，`row_version=1`，`created_at=recorded_at`，`tenant_id=reservation.tenant_id`。
  2. `budget_attempt` 追加一行：`tenant_id`、`reservation_id`、`ordinal`（1 起）、`outcome`（去首尾空白，1–64 字符）、`recorded_at`、`reconciliation_id`（唯一外键指向上述 `usage_reconciliation.id`）、`created_at`。
- `budget_attempt` 有 `UNIQUE(reservation_id, ordinal)`、`UNIQUE(reconciliation_id)`、`CHECK(ordinal >= 1)`、`CHECK(char_length(outcome) > 0)`，两个外键分别指向 `budget_reservation.id` / `usage_reconciliation.id`；索引 `ix_budget_attempt_tenant_reservation(tenant_id, reservation_id)`。
- `usage_reconciliation` 的既有 `ux_usage_reconciliation_key(repair_key)` 同时保证同 ordinal 只有一条对账行；`budget_attempt.reconciliation_id` 把“一行对账”与“ordinal/outcome/时间明细”一一关联，查询无需把审计或网关内存当账本。
- **不写费用**：新表没有费用/cost/实际用量列；新增的两个写入只碰 `usage_reconciliation`、`budget_attempt`，不更新 `budget_ledger`、`budget_reservation.status`、`usage_receipt`，不把未知费用记为 0。reservation 的 `settled`/`released` 仍只由成功结算或最终失败释放的既有路径设置。
- **与未知计费 pending 的兼容**：`settle_unknown` 既有路径及 `mark_reservation_pending` 完全未改，仍以 `repair_key='recon:<rid>'`、`status='pending'` 恰好写一行；无重试时既有 M02-EDGE 断言仍是 1 行。只有出现被放弃尝试时，才额外出现 `abandoned` 的 attempt 对账行（若之后转 pending，则 attempts + 1 条 pending）。
- `list_attempts` / `load_attempts` 按 `ordinal` 升序返回 `AttemptLedgerRecord`；`tenant_id` 过滤为纵深防御，读取前还校验权威预留所有租户。

### 4.2 `record_attempt` 签名、返回值、幂等与异常

`PgBudgetService.record_attempt` 与内存 `BudgetService.record_attempt` 一致：

```python
def record_attempt(
    self, reservation_id: UUID, attempt_no: int, outcome: str, *,
    tenant_id: UUID | None = None,
) -> bool
```

- 兼容 WP-016 现有位置调用 `hook(reservation.reservation_id, attempt_no, reason)`；第 4 个 `tenant_id` 是可选 keyword-only 校验入参。返回值 `True`=本次新增，`False`=同键已登记（幂等重放）。
- **幂等**：先插入 `usage_reconciliation ... ON CONFLICT (repair_key) DO NOTHING RETURNING id`。未返回行说明已有同键对账行，校验其 reservation/tenant 后返回 `False`；不会插入第二条对账或明细。明细再用 `ON CONFLICT (reservation_id, ordinal) DO NOTHING RETURNING id`；正常重复在第一步已返回。
- **先登记者权威**：同 `(reservation_id, ordinal)` 重放（即使 outcome 文本变化、时钟前进）不改写既有 outcome/recorded_at；重新查询得到首值。
- **并发**：两个独立 `PgBudgetService` 实例同时登记同 ordinal，由 `repair_key` 唯一索引串行化 + `ON CONFLICT DO NOTHING`，实测结果恰为 `[True, False]`，明细/对账各 1 行。进程内锁不承担跨实例正确性。
- **事务边界**：服务层 `with self._repo.transaction() as conn:` 内调 `repo.record_attempt(..., conn=conn)`；仓储 `_connection(conn)` 复用同一连接。单事务覆盖租户/预留校验、对账行插入、明细行插入。明细插入返回空（冲突）时显式抛 `DomainError(ErrorCode.QUOTA_EXCEEDED)` 让事务整体回滚；其他数据库异常原样上抛并由 `engine.begin()` 回滚，不吞错、不产生半写、不伪装成功。
- **异常行为**：
  - `DomainError(ErrorCode.QUOTA_EXCEEDED)`：reservation 不存在；显式 `tenant_id` 与权威预留租户不匹配；对账键/明细键异常冲突（回滚）。
  - `ValueError`：`attempt_no` 不是非 bool 正整数（0、负、True 等）；`outcome` 非字符串、空白或去空白后 >64 字符；`tenant_id` 非 UUID。
  - **跨租户口径**：既有三位置参数钩子不携带调用方租户，因此缺省时安全地取 `budget_reservation.tenant_id` 权威值（不信任调用方猜测的租户）；若可信调用方传 `tenant_id=...`，与权威预留租户不一致立即 fail-closed，且不写任何行。读取 `list_attempts(..., tenant_id=...)` 同样跨租户抛 `DomainError`，不泄露存在性。
- 内存实现使用同一 `normalize_attempt` 校验与同一 `AttemptLedgerRecord` 字段；在一个 `threading.Lock` 下检查权威 `_reservations`、拒绝未知/租户不符，按键一次性写入不可变记录，重复直接 `False`；不修改 `_ledgers`/`_reservations`/`_receipts`。

## 5. F6 保留断言与真实 PG 结果

### 5.1 保留测试（未修改任何 A16 文件）

```powershell
$env:INDUSTRIAL_TEST_PG_URL = 'postgresql+psycopg://postgres@localhost:5432/s01_migration_test_ds0027'
uv run pytest tests/integration/test_wp016_f6_attempt_reconciliation.py -q -m integration
```

- 整改前：退出 1，`2 failed`（见 §2）。
- 整改后（`f6-after-fix.log`）：**退出 0，`2 passed in 0.98s`**；真实 PG `s01_migration_test_ds0027`（0005）+ Redis `localhost:6379/15`。F6 两例文件名/函数名保持 A16 原样，未 skip/xfail/改断言。

### 5.2 同栈诊断的真实事实（`uv run python ../../deliverables/DS-0027/f6_diagnostic.py`，退出 0）

诊断调用 A16 既有 `build_pg_stack` / `make_request` / `ok_response` / `reconciliation_rows`，仅打印事实；输出 `f6-post-fix-gateway-diagnostic.log`：

| 路径 | suite reservation_id | reservation 状态 | gateway attempt_records | audit `model_gateway.attempt` | usage_reconciliation 行数 / status | budget_attempt (ordinal, outcome, recorded_at) | balance (available, reserved, spent) minor | usage_receipt |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 重试两次后成功（第 3 次 200） | `6a1408fe-4a2f-453c-81bf-e915a16f8d57` | `settled` | `[1, 2]` | 2 | **2**（均为 `abandoned`） | `(1, server_error, 2026-12-25T00:00:00+00:00)`、`(2, server_error, 2026-12-25T00:00:00+00:00)` | `(999960, 0, 40)`，和=1,000,000 | 1 |
| 500 全部耗尽（max_retries=2） | `80960591-c992-446d-9e1c-5a8b3c7cfcc6` | `released` | `[1, 2]` | 2 | **2**（均为 `abandoned`） | `(1, server_error, 2026-12-25T00:00:00+00:00)`、`(2, server_error, 2026-12-25T00:00:00+00:00)` | `(1000000, 0, 0)`，和=1,000,000 | 0 |

- 两条路径传输次数均为 3（初始 + 2 重试），`Provider` 错误码 `PROVIDER_UNAVAILABLE`，`PgBudgetService.record_attempt.callable=True`。
- `usage_reconciliation` 实际行可查：`status='abandoned'`，`repair_key='attempt:<rid>:1'` / `'attempt:<rid>:2'`；由 `reconciliation_id` 关联 `budget_attempt` 后，ordinal、outcome、recorded_at、tenant_id 均可查，且两条对账行的 tenant/reservation 与明细一致。
- 直接 SQL 回查（`f6-pytest-db-facts.log`）也确认 pytest 刚生成的两条 reservation：`44c9af00-e426-495f-8c6d-80ed5f5b974e` 为 `released`、`budget_attempt_rows=2`、`usage_reconciliation_rows=2`、`abandoned_recon_rows=2`、`pending_recon_rows=0`、`usage_receipt_rows=0`；`d4f464ff-9576-423b-8854-8136a915474d` 为 `settled`、两表各 2、`abandoned=2`、`pending=0`、`usage_receipt_rows=1`。二者明细均为 ordinal 1/2、outcome `server_error`、时间 `2026-12-25T00:00:00+00:00`，`repair_key` 与 reservation 对应。

代表性 SQL：

```sql
SELECT a.ordinal, a.outcome, a.recorded_at, ur.status AS reconciliation_status,
       ur.repair_key, ur.tenant_id = a.tenant_id
       AND ur.reservation_id = a.reservation_id AS tenant_and_reservation_agree
FROM budget_attempt a JOIN usage_reconciliation ur ON ur.id = a.reconciliation_id
WHERE a.reservation_id = :r ORDER BY a.ordinal;
```

## 6. 迁移 0005 证据

- 文件：`migrations/versions/0005_budget_attempt_reconciliation.py`；`revision="0005"`、`down_revision="0004"`、`branch_labels=None`、`depends_on=None`。
- `uv run alembic heads` → 退出 0，唯一输出 **`0005 (head)`**（单 head）。
- 新空库 `s01_migration_test_ds0027_roundtrip` 真实往返（`roundtrip-*.log`）：
  - `alembic upgrade head` → 退出 0，版本 `0005`；`budget_ledger/usage_receipt/budget_reservation/usage_reconciliation/budget_attempt` 均存在。
  - `alembic downgrade -1` → 退出 0，版本 `0004`；旧四表均仍存在，`budget_attempt=False`（只逆序删除 0005 对象，未触 0001–0004）。
  - 再次 `alembic upgrade head` → 退出 0，版本 `0005`；`budget_attempt=True`，约束/索引重新出现。
  - upgrade 后实测约束：`budget_attempt_pkey`、`budget_attempt_reconciliation_id_fkey`、`budget_attempt_reservation_id_fkey`、`ck_budget_attempt_ordinal_positive`、`ck_budget_attempt_outcome_nonempty`、`ux_budget_attempt_reconciliation`、`ux_budget_attempt_reservation_ordinal`；索引：`budget_attempt_pkey`、`ix_budget_attempt_tenant_reservation`、`ux_budget_attempt_reconciliation`、`ux_budget_attempt_reservation_ordinal`。
- 仅 ADD：迁移内没有 `op.alter_column` / 对既有表的 `op.drop_*`；downgrade 只 drop 新索引与新表。主测试库 `s01_migration_test_ds0027` 也已完成 0004→0005，`alembic current` 仍为 `0005 (head)`。

## 7. 四轨、回归与静态门禁（实际命令/退出码/计数）

| 检查 | 实际命令（UV_NO_SYNC=1, PYTHONUTF8=1） | 计数/结果 | 退出 |
| --- | --- | --- | --- |
| unit（离线，不设 PG/Redis） | `uv run pytest tests/unit -q` | **357 passed, 1 warning** | 0 |
| security（离线，不设 PG/Redis） | `uv run pytest tests/security -q -m security` | **47 passed** | 0 |
| contract（离线，不设 PG/Redis） | `uv run pytest -q -m contract` | **36 passed, 478 deselected, 1 warning** | 0 |
| integration（真实 PG `_ds0027` + Redis `/15`） | `uv run pytest tests/integration -q -m integration` | **80 passed, 1 warning**（44.10s） | 0 |
| M02 回归聚焦（真实 PG/Redis） | `uv run pytest tests/integration/test_wp015_ledger.py tests/integration/test_wp015_ledger_r2_fault.py tests/integration/test_wp015_migration_r2_verify.py tests/integration/test_wp015_verify.py tests/integration/test_wp016_verify_m02_merged.py tests/integration/test_wp016_f6_attempt_reconciliation.py -q -m integration` | **42 passed** | 0 |
| 新增 PG 隔离测试 | `uv run pytest tests/integration/test_ds0027_attempt_reconciliation.py -q -m integration` | **4 passed in 0.88s** | 0 |

- 既有 M02-FUNC/EDGE（`test_wp016_verify_m02_merged.py`）与 WP015 全组包含在 42 passed 中；无回归。`test_wp016_verify_m02_merged.py::test_m02_pg_cancel_pending_writes_reconciliation_and_keeps_reserved` 仍验证无尝试时 `len(recon)==1`、`status=pending`、`repair_key=recon:<rid>`。
- 新增 4 个真实 PG 用例分别验证：ordinal/outcome/recorded_at 与两表关联可查、重复先值幂等且余额/状态不变；非法入参/未知预留/跨租户均零新增；预置明细冲突时 `usage_reconciliation` 的待插入对账键回滚为 0（`orphan == 0`，只剩预置冲突明细）；两个独立服务实例并发同 ordinal 恰为一个 True/一个 False，两表各 1 行。

### 静态检查

| 命令 | 实际结果 | 退出 |
| --- | --- | --- |
| `uv run ruff check src tests tools` | All checks passed! | 0 |
| `uv run ruff format --check tests/unit/test_ds0027_attempt_ledger.py tests/integration/test_ds0027_attempt_reconciliation.py migrations/versions/0005_budget_attempt_reconciliation.py` | 3 files already formatted（仅新增文件检查） | 0 |
| `uv run mypy` | Success: no issues found in 48 source files | 0 |
| `uv run python tools/check_comments.py` | 注释规范检查 PASS | 0 |
| `uv run python tools/check_architecture.py` | 分层架构检查 PASS | 0 |
| `uv run python tools/check_secrets.py` | 密钥扫描 PASS | 0 |
| `uv run python tools/validate_starter.py --self-test` | Negative fixture checks: 4；Static package PASS（静态校验，不等于产品/真实模型验收） | 0 |

## 8. 冻结面与 Git 状态

- 开工已有工作区 `worktrees/DS-0027` 新建时仅基线；整改前 `git status --porcelain` 干净。
- 改动面仅为表中 3 个 M02 源码文件、新增 0005 迁移、2 个新增测试文件、本证据；未改 `specs/**`、`execution/**`（含 `EXECUTION_GRAPH.json`/`LEDGER.json`/`HANDOFF.md`）、`PACKAGE_MANIFEST.sha256`、`pyproject.toml`、`uv.lock`、`tests/conftest.py`、`migrations/versions/0001–0004`、A16 `tests/integration/test_wp016_*.py`/`_wp016_m02_stack.py`、`evidence/step-032-*`、WP-013/014/015 既有测试、他人 worktree。
- 实际冻结零差异命令：`git diff --exit-code 682ec93..HEAD -- uv.lock pyproject.toml PACKAGE_MANIFEST.sha256 specs execution tests/conftest.py migrations/versions/0001_initial_runtime.py migrations/versions/0002_outbox_and_aux.py migrations/versions/0003_governance_resources_releases.py migrations/versions/0004_authoritative_resources_m02.py tests/integration/test_wp016_f6_attempt_reconciliation.py tests/integration/_wp016_m02_stack.py evidence/step-032-wp-016-verification.md` → 退出 0（无输出）。`git diff --exit-code 682ec93..HEAD -- uv.lock pyproject.toml PACKAGE_MANIFEST.sha256` 亦退出 0。
- 提交后复核：`git status --porcelain` 为空；`git show --stat --oneline HEAD` 仅列出上述 7 个文件（含本证据）。未 merge、未 push、未动 master/integration/ds-S02。
- 完整提交 SHA 以 A13 回执/`git rev-parse HEAD` 为准；本证据随同一整改提交落盘，避免自引用哈希。

## 9. 新缺陷、遗留、BLOCKED

- 新增代码缺陷：无。四轨与静态门禁实际全绿；F6 两例实际转绿。
- 遗留流程：A10·DS 对 0005 与账本口径的正式评审（本回执已给设计点）、A16·DS 独立复验、A04·DS 最终独立验收尚未发生；A13 自检不代替验收。
- `IN02` 真实 Provider 轨保持 **BLOCKED**（未授权真实外发/付费）；全部测试使用真实本地 PG/Redis 与既有 MockTransport，不宣称真实模型效果/成本。
