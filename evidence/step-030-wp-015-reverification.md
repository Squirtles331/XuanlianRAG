# STEP-030 WP-015 整改后复验（DS-0015 / A16 自动化测试）

> 本文件为 A16·DS 自动化测试对 **WP-015 全量整改成果**的整改后复验证据（STEP-030 复验）。
> 初次验证失败记录保留于 `evidence/step-030-wp-015-verification.md`（记录初次 FAIL，不覆盖）。
> 自检/复验不等于验收；最终由 A04·DS 发布验收独立复核（含迁移契约核验），
> A16 复验结果与 A10·DS 迁移评审共同供 A04 独立验收。

## 0. 执行者 / 时间 / 环境

| 项 | 值 |
| --- | --- |
| 执行角色 | A16·DS 自动化测试 |
| 复验时间 | 2026-12-24 23:55 ~ 2026-12-25 00:02 (Asia/Shanghai) |
| 操作系统 | Windows（PowerShell 7，x86_64-pc-windows-msvc） |
| Python | 3.14.5（`requires-python >=3.13,<3.15`） |
| uv | 0.11.20 |
| git | 2.47.0.windows.1 |
| PostgreSQL | 16.14 @ `localhost:5432`（Test-NetConnection 可达） |
| Redis | `localhost:6379`（可达） |
| 隔离库 | `s01_migration_test`（唯一允许做 downgrade/upgrade 的库） |

环境变量口径（仅在 alembic/integration 设置；unit/security/contract 保持离线不设 PG 变量）：

```powershell
$env:INDUSTRIAL_TEST_PG_URL  = "postgresql+psycopg://postgres@localhost:5432/s01_migration_test"
$env:INDUSTRIAL_DATABASE_URL = "postgresql+psycopg://postgres@localhost:5432/s01_migration_test"
$env:INDUSTRIAL_TEST_REDIS_URL = "redis://localhost:6379/0"
```

## 1. 分支 / 基线 / commit

| 项 | 值 |
| --- | --- |
| 仓库（只读） | `D:\Project\ai企业知识库问答-implementation` |
| 自建 worktree | `...\A16-automation-qa\worktrees\DS-0015` |
| 自建分支 | `feat/ds-DS-0015-step-030-wp-015-reverify` |
| 基线（整改分支） | `feat/ds-DS-0014-step-030-wp-015-remediation-r1` @ `e7fc54dc2f7a3c59184d1fa0a4c46d98821a97db` |
| 整改链 | `c30eac9 → … → db46350 → 2fd0f25 → e7fc54d`（线性，`git merge-base --is-ancestor` 逐段退出码均为 0） |

拓扑核验（退出码 0 = 祖先成立）：

```
db46350 ancestor of 2fd0f25 : 0
2fd0f25 ancestor of e7fc54d : 0
db46350 ancestor of e7fc54d : 0
c30eac9 ancestor of db46350 : 0
DS-0014 r1 tip = e7fc54d…（= 基线）
DS-0011 verify tip = db46350…（原 DS-0011 验证）
```

`git log db46350..e7fc54d` 恰两段整改：

```
e7fc54d fix(ds-DS-0014): STEP-030 WP-015 迁移0004 + DEF-001/002/003（逐预留权威/重启可恢复/逐预留对账）
2fd0f25 fix(ds-DS-0014): STEP-030 WP-015 整改 DEF-004/DEF-005（跨租户子划拨拒绝 + 分层限额接入）
```

## 2. 本轮改动清单

仅新增 1 个证据文件（本文件）；未改 `src/**`、`migrations/**`、A13 自测、A16 旧验证测试、
未动冻结文件、未改 LEDGER/HANDOFF。

```
evidence/step-030-wp-015-reverification.md   （新增）
```

辅助脚本（迁移 schema 只读检查 / 观察项验证）置于 worktree 之外
`deliverables/DS-0015-scratch/`，不入库、不污染 `git status`。

## 3. 原 5 项缺陷断言：保留并证明转绿

### 3.1 原 A16 验证文件零改动核验

`git diff db46350..e7fc54d -- tests/unit/test_wp015_verify.py tests/contract/test_wp015_contract.py tests/integration/test_wp015_verify.py`

结果：**空（0 行）**，`git diff --quiet` 退出码 0 —— 三个原 A16 文件在整改段内字节级未被 A13 改动，
5 项 `test_defect_*` 断言原文保留（未弱化/未跳过/未 xfail）。

### 3.2 逐项转绿证据

命令（PG 环境已设，仅命中 5 项缺陷断言）：

```
uv run pytest tests/unit/test_wp015_verify.py tests/integration/test_wp015_verify.py \
    -k 'test_defect_' -m 'unit or integration' -v
```

输出摘录（退出码 0）：

```
tests/unit/test_wp015_verify.py::test_defect_cross_tenant_child_carve_rejected PASSED [ 20%]
tests/unit/test_wp015_verify.py::test_defect_project_level_budget_not_enforced PASSED [ 40%]
tests/integration/test_wp015_verify.py::test_defect_authoritative_tables_exist PASSED [ 60%]
tests/integration/test_wp015_verify.py::test_defect_reservation_survives_restart PASSED [ 80%]
tests/integration/test_wp015_verify.py::test_defect_unknown_pending_is_per_reservation PASSED [100%]
====================== 5 passed, 30 deselected in 1.24s =======================
```

| 缺陷 | 断言 | 结果 |
| --- | --- | --- |
| DEF-004 | `test_defect_cross_tenant_child_carve_rejected` | **PASS** |
| DEF-005 | `test_defect_project_level_budget_not_enforced` | **PASS** |
| DEF-001 | `test_defect_authoritative_tables_exist` | **PASS** |
| DEF-002 | `test_defect_reservation_survives_restart` | **PASS** |
| DEF-003 | `test_defect_unknown_pending_is_per_reservation` | **PASS** |

**5 passed / 0 failed / 0 skipped**。原失败断言（`pytest.raises(DomainError)`、
`assert not missing`、`pytest.fail(...)` 语义）全部原样保留并在整改后转绿。

## 4. 四轨独立复跑计数

| 轨 | 命令 | 结果 | 退出码 | A13 声称 | 一致 |
| --- | --- | --- | --- | --- | --- |
| unit | `uv run pytest tests/unit -q`（离线，不设 PG 变量） | **176 passed** | 0 | 176/0 | ✓ |
| security | `uv run pytest tests/security -q -m security`（离线） | **8 passed** | 0 | 8/0 | ✓ |
| contract | `uv run pytest tests/contract -q`（离线） | **12 passed** | 0 | 12/0 | ✓ |
| integration | `uv run pytest tests/integration -q -m integration`（PG+Redis） | **39 passed** | 0 | 39/0 | ✓ |

集成轨输出摘录：`39 passed, 1 warning in 37.84s`（warning 为 starlette/httpx 迁移建议，
属 S00/ADR-S00-001 已登记观察项，非失败）。

## 5. A13 测试改动审阅（任务 A.4）

`git diff --stat db46350..e7fc54d`（测试相关）：

```
tests/integration/test_wp015_ledger.py  |  10 +-
tests/unit/test_wp015_remediation.py    | 129 ++++++++++++
```

- `tests/unit/test_wp015_remediation.py`（2fd0f25 新增，129 行）：4 条用例
  `test_defect004_cross_tenant_child_carve_rejected_code`、
  `test_defect005_multi_level_min_no_scope_agent_node`、
  `test_defect005_precise_project_scope_resolution`、
  `test_defect005_model_level_scope_filter`，为 scope 精确层级解析/跨租户划拨被拒后父预留不减缩的**补充回归**。
  **无删除用例、无 skip/xfail、无放宽**（离线、固定时钟显式注入）。
- `tests/integration/test_wp015_ledger.py`（e7fc54d 10 行）：
  `test_pending_retains_reserved_not_zero` 由「整根账本 mark_pending」改为「逐预留 `settle_unknown`」口径
  （`service.reserve → service.settle_unknown(reservation_id)`，断言 `pending.status == ReservationStatus.PENDING`），
  聚合断言保留 `reserved_minor == 20_000`、`available_minor == 980_000`。**仅语义适配/加强，无削弱**。

结论：A13 测试改动为语义适配与补充加强，无删用例、无 skip/xfail、无放宽，未发现削弱项。

## 6. 迁移 0004 静态 + 真实 PG 往返核验

### 6.1 静态检查

`migrations/versions/0004_authoritative_resources_m02.py`：

- `revision = "0004"`、`down_revision = "0003"`、`branch_labels = None`（单 head）。
- `uv run alembic heads` → `0004 (head)`（**仅单个 head，无多 head**），退出码 0。
- `uv run alembic history` → `0001 → 0002 → 0003 → 0004`（线性链，无分支）。
- `upgrade()` 仅含 4 个 `create_table`（`budget_reservation`/`quota_policy`/`price_revision`/`usage_reconciliation`）
  与 5 个 `create_index`（`ix_budget_reservation_tenant_root`/`ix_budget_reservation_parent`/
  `ux_quota_policy_scope`/`ux_price_revision`/`ux_usage_reconciliation_key`）；
  **无任何对既有表（`budget_ledger`/`usage_receipt`/audit/revocation/resource_acl 等 0003 及更早表）的 `ALTER`/`DROP`**。
- `downgrade()` 仅按逆依赖顺序 `drop_table` 4 张新表：
  `usage_reconciliation → price_revision → quota_policy → budget_reservation`（upgrade/downgrade 成对）。

### 6.2 真实 PG 往返（仅隔离库 s01_migration_test）

逐步命令与退出码（INFO 日志经 stderr，退出码以 `$LASTEXITCODE` 为准）：

| 步骤 | 命令 | 结果 | 退出码 |
| --- | --- | --- | --- |
| 1 | `alembic current` | `0004 (head)`（A13 自测后遗留于 head） | 0 |
| 2 | `alembic heads` | `0004 (head)` 单 head | 0 |
| 3 | `alembic downgrade -1`（0004→0003） | `Running downgrade 0004 -> 0003` | 0 |
| 4 | 核验 0003：4 张新表消失、既有表/数据仍在 | 见下 | — |
| 5 | `alembic upgrade head`（0003→0004） | `Running upgrade 0003 -> 0004` | 0 |
| 6 | 核验 0004：4 张新表存在、数据仍在 | 见下 | — |
| 7 | `alembic downgrade -1`（0004→0003，二次） | `Running downgrade 0004 -> 0003` | 0 |
| 8 | 核验 0003：4 表消失、数据仍在 | 见下 | — |
| 9 | `alembic upgrade head`（0003→0004，最终） | `Running upgrade 0003 -> 0004` | 0 |
| 10 | `alembic current` / `alembic heads` | `0004 (head)` | 0 |
| 11 | 集成测试 | `39 passed` | 0 |

#### downgrade 后（0003）既有表零变更证明

```
ALL_TABLES: ['active_binding','alembic_version','audit_event','budget_ledger','execution_receipt',
 'human_action_request','inbox_receipt','outbox_delivery','outbox_event','release_manifest',
 'resource_acl','revocation_event','runtime_variable','step_attempt','step_run','task',
 'task_event','task_run','usage_receipt']
ALEMBIC_VERSION: 0003
=== budget_reservation present=False ===
=== quota_policy present=False ===
=== price_revision present=False ===
=== usage_reconciliation present=False ===
  budget_ledger: 20 rows
  usage_receipt: 10 rows
```

4 张新表全部消失；`budget_ledger`（20 行）、`usage_receipt`（10 行）及 0003 既有 18 张表
（active_binding/audit_event/…/usage_receipt）**全部保留，数据未丢**，无 ALTER/DROP 既有表。

#### upgrade 后（0004）4 表存在

```
ALL_TABLES: [… 'budget_ledger','budget_reservation','execution_receipt',…
  'price_revision','quota_policy',… 'usage_receipt','usage_reconciliation']
ALEMBIC_VERSION: 0004
=== budget_reservation present=True ===
=== quota_policy present=True ===
=== price_revision present=True ===
=== usage_reconciliation present=True ===
  budget_ledger: 20 rows
  usage_receipt: 10 rows
```

### 6.3 4 张新表列/约束/索引只读核验（SQLAlchemy inspector）

- **`budget_reservation`（逐预留权威）**：PK `id`；`ledger_id` FK→`budget_ledger.id`（parent/ledger 关系）；
  `parent_reservation_id` FK→自表（父子预留关系）；`row_version`（CAS 字段）；`reserved_minor`/`status`/`level`/`price_revision`。
  索引 `ix_budget_reservation_tenant_root(tenant_id, root_run_id)`、`ix_budget_reservation_parent(parent_reservation_id)`。
  **观察**：无独立 `receipt` 列，receipt 唯一幂等由 `usage_receipt.idempotency_key`（`ux_usage_receipt_key`）承载 → 交 A04 核验语义。
- **`quota_policy`**：含 `revision`（不可变）与 `row_version`；唯一索引
  `ux_quota_policy_scope(tenant_id, level, project_id, agent_id, root_run_id, model_profile_id, node_id, revision)`。
- **`price_revision`**：唯一索引 `ux_price_revision(model_profile_id, revision)`。
- **`usage_reconciliation`**：唯一索引 `ux_usage_reconciliation_key(repair_key)`；FK `reservation_id`→`budget_reservation.id`（逐预留关联）。

## 7. 冻结/锁零改动核验

`git diff c30eac9..e7fc54d -- specs execution PACKAGE_MANIFEST.sha256 pyproject.toml uv.lock`

结果：**空（0 行）** —— specs/执行图/需求/测试用例/manifest 哈希/pyproject/uv.lock 在整改段内零改动。

本轮提交后 `git status --porcelain` 应为干净；`git diff --stat` 仅本证据文件。

## 8. 静态门禁真实执行

| 命令 | 结果 | 退出码 |
| --- | --- | --- |
| `uv run ruff check src tests tools migrations` | `All checks passed!` | 0 |
| `uv run mypy` | `Success: no issues found in 42 source files` | 0 |
| `uv run python tools/check_comments.py` | `注释规范检查 PASS` | 0 |
| `uv run python tools/check_architecture.py` | `分层架构检查 PASS` | 0 |
| `uv run python tools/check_secrets.py` | `密钥扫描 PASS` | 0 |
| `uv run python tools/validate_starter.py --self-test` | 静态 PASS（modules=27/phases=13/work_packages=78/steps=156/requirements=150/cases=368/gates=17） | 0 |

另执行 `uv run ruff format --check src tests tools`（非本轮必查项，属观察）：**退出码 1**，
报「32 files would be reformatted」——为基线既有格式漂移（本轮零 `src/**` 改动，非复验引入），
留观察项，不属本轮门禁范围。

## 9. 观察项（交 A04 / A10 裁定，不自改）

1. **`quota_policy` 唯一键含 nullable scope 维度**（A13 已提示的待 A10 评审点）：
   实测在 `s01_migration_test` 插入两条相同 `(tenant_id, level='TENANT', revision=1)` 且 scope
   （project_id/agent_id/root_run_id/model_profile_id/node_id）全 NULL 的记录，**均插入成功**，
   复现「PG 下 NULL 互不冲突」行为；验证后回滚（0 行残留）。→ 交 A10/A04 裁定，不自改迁移。
2. `budget_reservation` 无独立 receipt 列，receipt 唯一幂等由 `usage_receipt.idempotency_key` 承载（见 6.3）。
3. `ruff format --check` 32 文件待格式化（基线预存漂移，非本轮引入）。
4. A13 自测 `tests/integration/test_wp015_ledger.py` 的 `_engine()` 对 PG 不可达用 `pytest.skip`，
   而 A16 `test_wp015_verify.py` 用 `pytest.fail`（BLOCKED）；本次 PG 可达，集成 39 passed、0 skipped，
   无实际影响，仅记录口径差异。

## 10. BLOCKED

- **IN01 / IN02 NOT_PROVIDED**：真实 provider / 付费联调仍 **BLOCKED**（本轮不发起真实付费调用）。
- **OBS-2（call_count 缩放）**：仍待 A01 裁定，本轮不擅自扩围。

## 11. 自检结论

- 原 5 项 `test_defect_*` 失败断言**原样保留、未弱化，已全部转绿**（5 passed / 0 failed / 0 skipped）。
- 四轨独立复跑：unit 176 / security 8 / contract 12 / integration 39，**全部 0 failed**，与 A13 声称一致。
- 迁移 0004：单 head、down_revision=0003、仅 ADD 表/索引、upgrade/downgrade 成对可逆；
  真实 PG 往返两轮 downgrade/upgrade 均退出码 0，downgrade 后 4 新表消失、既有 18 表 + 数据零变更，
  upgrade 后 4 表重建，集成测试 39 passed。
- 冻结/锁零改动；ruff check / mypy / check_comments / check_architecture / check_secrets / validate_starter 全 PASS。
- 观察项与 BLOCKED 已如实记录，未伪造、未删跳弱化、未破坏性操作（downgrade/upgrade 仅限隔离库）。

**建议 STEP-030 state：`ENGINEERING_PASS`**（工程门禁全绿；nullable scope 唯一键与 receipt 语义为
A10/A04 裁定观察项，IN01/IN02 真实付费与 OBS-2 缩放维持 BLOCKED/待裁定，不影响工程门禁）。
自检/复验不等于验收，最终由 A04 独立复核（含迁移契约核验）。
