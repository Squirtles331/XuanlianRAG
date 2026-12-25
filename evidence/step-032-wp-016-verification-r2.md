# DS-0027｜STEP-032 WP-016 复验 R2（F6-DS0026-01 第 1 轮整改后，A16 独立复验）

- 执行者：A16·DS 自动化测试
- 派发：A03·DS 故障协调（任务 DS-0027；F6 第 1 轮整改后 STEP-032 复验）
- 执行时间：2026-12-25 18:54 起（Asia/Shanghai；本文件写于约 19:00）
- 候选：`906e4cac103dce3edb3f168336a5539be7359607`（`fix/ds-DS-0027-f6-attempt-ledger`，A13 worktree）
- 基线/父：`682ec9322d3e3db03a82d8cdde4a1996e0065285`（A16 DS-0026 头）
- 结论先行：**STEP-032 复验 PASS。** F6-DS0026-01 唯一开放缺陷已由第 1 轮整改闭环：原保留失败断言 `tests/integration/test_wp016_f6_attempt_reconciliation.py` 实测 **2 passed / 0 failed / 0 skipped，exit 0**（DS-0026 为 2 failed），并在真实 PG 中独立回查到 2 条 reservation 各 2 条 `usage_reconciliation(status=abandoned)` 与 2 条 `budget_attempt(ordinal 1/2、outcome、recorded_at)` 一一关联；迁移 `0005 (head)` 唯一、干净空库 upgrade→downgrade→upgrade 成功；四轨（unit/security/contract/integration）**0 failed / 0 skipped**；静态门禁全 PASS；**未发现新缺陷**；IN02 真实 provider 保持 **BLOCKED**。**建议 STEP-032 进入 A04·DS 独立验收。**

## 1. 环境、分支与工作树

| 项 | 值 |
|---|---|
| 本轮 worktree | `C:\Users\s\Doubao\chats\2026-12-22\new-chat\enterprise-agent-team\workspace\ds\A16-automation-qa\worktrees\DS-0027`（新建；此前不存在） |
| 本轮分支 | `feat/ds-DS-0027-step-032-f6-reverify`（新建，自 `906e4ca` 拉出；此前不存在） |
| 候选 HEAD（复验起点） | `906e4cac103dce3edb3f168336a5539be7359607`，父 `682ec9322d3e3db03a82d8cdde4a1996e0065285` |
| 本轮证据 commit | 仅新增本文件 `evidence/step-032-wp-016-verification-r2.md`；其 parent 为 `906e4cac103dce3edb3f168336a5539be7359607`；最终分支头 SHA 见回传 A03 的交付消息（文件不能自含自身 commit 哈希） |
| 旧 worktree | A16 `worktrees/DS-0026` 未触碰：HEAD `682ec93`、分支 `feat/ds-DS-0026-step-032-wp-016-reverify-merged`、`git status --porcelain` 空；A13 `worktrees/DS-0027` 未触碰（HEAD `906e4ca`、status 空）；未动 A10/他人 worktree |
| 共享引用 | `integration/ds-S02` 仍 `b3d117194dc8c22c6168cc0585fb50afd2b36810`；`master` 仍 `f947967073de6c7421de564912b869d516ac8da7`；未 merge / push / rebase |
| Python / uv | Python 3.14.5；uv 0.11.20；pytest 9.2.0；SQLAlchemy 2.1.10；psycopg 3.3.10；alembic 1.20.1；redis-py 8.2.1；httpx 0.29.0；ruff 0.17.8；mypy 2.5.0 |
| 新 worktree `.venv` | 在新 worktree 实跑 `uv sync --frozen` → exit 0（新建 `.venv`，安装 93 个包，构建 `industrial-ai @ file:///…/A16-automation-qa/worktrees/DS-0027`；`uv.lock` 未改写）。`uv run python -c "import industrial_ai; print(industrial_ai.__file__)"` → `…\A16-automation-qa\worktrees\DS-0027\src\industrial_ai\__init__.py`；`.venv/Lib/site-packages/_editable_impl_industrial_ai.pth` 指向该新 worktree 的 `src`（未误 import DS-0026 旧源码） |
| 真实 PostgreSQL | PostgreSQL 16.14，`localhost:5432`；**本轮自建独占全新隔离库 `s01_migration_test_ds0027_a16`**（不存在→创建；F6 后再次 DROP/CREATE 重新做空库）；未使用/未触碰 A13 `_ds0027`/`_roundtrip`、A10 `_a10_ds0027_review`、旧 `_ds0026` 或共享 `s01_migration_test` |
| 真实 Redis | `localhost:6379` 逻辑库 **/14**（PING=True；运行前 dbsize=0，重置时 flushdb 后 dbsize=0）；未用 /0 或 A13 /15 |
| 环境变量 | 全程 `UV_NO_SYNC=1`、`PYTHONUTF8=1`；alembic/integration 设 `INDUSTRIAL_DATABASE_URL`=`INDUSTRIAL_TEST_PG_URL`=`postgresql+psycopg://postgres@localhost:5432/s01_migration_test_ds0027_a16`、`INDUSTRIAL_TEST_REDIS_URL=redis://localhost:6379/14`；unit/security/contract 轨**不设** PG/Redis 变量（运行时核实 `INDUSTRIAL*` 环境变量数=0） |
| 真实外发 | **零**：全部为 `httpx.MockTransport` 或本地回环；未真实调用 provider、未付费；IN02 保持 BLOCKED |

## 2. 候选完整性与冻结核对

| 命令 | 实际输出 / 退出码 |
|---|---|
| `git rev-parse HEAD` | `906e4cac103dce3edb3f168336a5539be7359607` |
| `git log -1 --format='%H%nparents=%P%nsubject=%s'` | parents=`682ec9322d3e3db03a82d8cdde4a1996e0065285`；subject=`fix(ds-DS-0027): 补齐 M02 被放弃尝试账本对账并迁移 0005` |
| `git diff --name-status 682ec93..906e4ca` | 恰 7 个文件（见下表）；exit 0 |
| `git diff --shortstat 682ec93..906e4ca` | `7 files changed, 1084 insertions(+), 3 deletions(-)`；exit 0 |
| 冻结路径 diff：`git diff --name-only 682ec93..906e4ca -- specs execution PACKAGE_MANIFEST.sha256 pyproject.toml uv.lock tests/conftest.py 'tests/integration/test_wp016_*.py' tests/integration/_wp016_m02_stack.py evidence/step-032-wp-016-verification.md src/industrial_ai/platform/model_gateway migrations/versions/0001_initial_runtime.py migrations/versions/0002_outbox_and_aux.py migrations/versions/0003_governance_resources_releases.py migrations/versions/0004_authoritative_resources_m02.py` | 输出**空**（0 行）；exit 0 |
| `git status --porcelain`（复验全程至写本文件前） | 空；exit 0 |
| 旧 worktree / 分支核对 | DS-0026 `682ec93` 且 status 空；A13 DS-0027 `906e4ca`；`integration/ds-S02`=`b3d1171`；`master`=`f947967` |

候选相对 `682ec93` 的改动面（与派工单一致）：

| 状态 | 路径 |
|---|---|
| A | `evidence/step-033-f6-attempt-reconciliation-remediation.md` |
| A | `migrations/versions/0005_budget_attempt_reconciliation.py` |
| M | `src/industrial_ai/platform/resources/__init__.py` |
| M | `src/industrial_ai/platform/resources/budget.py` |
| M | `src/industrial_ai/platform/resources/ledger.py` |
| A | `tests/integration/test_ds0027_attempt_reconciliation.py` |
| A | `tests/unit/test_ds0027_attempt_ledger.py` |

> `tests/integration/test_wp016_f6_attempt_reconciliation.py`、`_wp016_m02_stack.py`、既有 WP-016/015/014 测试与断言相对 `682ec93` **零 diff**（未被修改、未跳过、未弱化）。

## 3. 迁移 / 单 head / 全新空库往返

| 步骤（DB=`s01_migration_test_ds0027_a16`） | 实际结果 | exit |
|---|---|---:|
| `uv run alembic heads` | 仅一行 `0005 (head)`（单 head） | 0 |
| 空库 `alembic current` | 无输出（未迁移；public 表 0） | 0 |
| `alembic upgrade head`（空库，0 表） | 0001→0002→0003→0004→0005 全成功；`alembic current`=`0005 (head)` | 0 |
| `alembic downgrade -1` | `0005 → 0004`；`alembic current`=`0004` | 0 |
| 降级后实查 | `budget_attempt` 不存在；0004 四表 `budget_reservation`/`quota_policy`/`price_revision`/`usage_reconciliation` 均存在；`usage_reconciliation` 既有索引 `usage_reconciliation_pkey`、`ux_usage_reconciliation_key` 原样仍在 | 0（辅助 SQL） |
| `alembic upgrade head`（再升级） | `0004 → 0005`；`alembic current`=`0005 (head)` | 0 |
| 升级后实查 `budget_attempt` | 8 列：`id` uuid NO、`tenant_id` uuid NO、`reservation_id` uuid NO、`ordinal` integer NO、`outcome` varchar NO、`recorded_at` timestamptz NO、`reconciliation_id` uuid NO、`created_at` timestamptz NO default `now()` | 0（辅助 SQL） |

约束/索引实查（`pg_constraint` / `pg_indexes`，均在 upgrade 后实际存在）：

- PK `budget_attempt_pkey (id)`；FK `budget_attempt_reservation_id_fkey` → `budget_reservation(id)`；FK `budget_attempt_reconciliation_id_fkey` → `usage_reconciliation(id)`。
- CHECK `ck_budget_attempt_ordinal_positive`：`ordinal >= 1`；CHECK `ck_budget_attempt_outcome_nonempty`：`char_length(outcome) > 0`。
- UNIQUE `ux_budget_attempt_reservation_ordinal (reservation_id, ordinal)`；UNIQUE `ux_budget_attempt_reconciliation (reconciliation_id)`；普通索引 `ix_budget_attempt_tenant_reservation (tenant_id, reservation_id)`。
- 独立约束探针（真实 PG，逐条事务后回滚，仅用隔离库中测试数据）：重复 `(reservation_id, ordinal)` → `UniqueViolation ux_budget_attempt_reservation_ordinal`；`ordinal=0` → `CheckViolation ck_budget_attempt_ordinal_positive`；空 outcome → `CheckViolation ck_budget_attempt_outcome_nonempty`；未知 reservation → `ForeignKeyViolation budget_attempt_reservation_id_fkey`；未知 reconciliation → `ForeignKeyViolation budget_attempt_reconciliation_id_fkey`；重复 `reconciliation_id` → `UniqueViolation ux_budget_attempt_reconciliation`。均按预期被 DB 拒绝。
- `0005` 文件只读核对：`revision='0005'`、`down_revision='0004'`、`branch_labels=None`、`depends_on=None`；upgrade 仅 `create_table` + `create_index`；downgrade 仅 `drop_index` + `drop_table`；无 ALTER/DROP 0001–0004 对象、无回填。`migrations/versions/0001–0004` git diff 空。

## 4. F6 两例复验（必须转绿）+ 真实 PG 独立回查

### 4.1 用例实测

命令（真实 PG `s01_migration_test_ds0027_a16`、Redis /14；DB 为刚升级到 0005 的干净库）：

```
uv run pytest tests/integration/test_wp016_f6_attempt_reconciliation.py -q -m integration
```

**结果：`2 passed in 0.99s`，exit 0；0 failed，0 skipped**（执行 18:56:44–18:56:47）。对照 DS-0026 @ `682ec93` 同两例为 `2 failed`（保留断言 `len(usage_reconciliation) >= 2`）。该测试文件相对 `682ec93` 零改动。

### 4.2 独立回查 DB（非测试日志自述：F6 跑完后用独立 SQL 脚本直查）

F6 两例运行后 DB 中恰有 2 条 `budget_reservation`、4 条 `budget_attempt`；逐条回查（`usage_reconciliation r JOIN budget_attempt a ON a.reconciliation_id = r.id`）：

| reservation_id | reservation 最终状态 | `usage_reconciliation` 行数 / 状态 | `budget_attempt` ordinal | outcome | `recorded_at` | `repair_key` | 一一关联 |
|---|---|---|---:|---|---|---|---|---|
| `eee751ad-ab8b-40f9-843a-b0a048eeb3fb`（tenant `63c0073d-89ec-4f98-8c2a-802447503069`）重试后成功 | `settled`（row_version=2, reserved_minor=32768） | 2；均 `abandoned` | 1, 2 | server_error, server_error | `2026-12-25 08:00:00+08:00`（= `2026-12-25T00:00:00Z`，FrozenClock NOW） | `attempt:eee751ad-ab8b-40f9-843a-b0a048eeb3fb:1`、`…:2` | `a.reconciliation_id = r.id` 均 True；tenant/reservation 匹配 True |
| `54779152-bc84-4b58-8e3d-94fa80d12d02`（tenant `39d32f3a-4c9c-4ebf-9c87-6e1cad159f65`）重试耗尽 | `released`（row_version=2, reserved_minor=32768） | 2；均 `abandoned` | 1, 2 | server_error, server_error | 同上 `2026-12-25 08:00:00+08:00` | `attempt:54779152-bc84-4b58-8e3d-94fa80d12d02:1`、`…:2` | True；匹配 True |

- `usage_reconciliation.created_at` = `recorded_at`（均服务注入 FrozenClock 的 `2026-12-25 08:00:00+08:00`），`row_version=1`，`updated_at=NULL`；`budget_attempt.created_at` 为 DB `now()`（`2026-12-25 18:56:47.02–.13+08:00`，表默认）。
- 逐条明细样本：settled 预留 ordinal 1 → attempt `67a6376e-d52a-4e1e-a7eb-f707dc28e521` ↔ recon `17f12a03-59c1-4188-a5ec-e6431324a002`；ordinal 2 → `c8e608b0-6fea-4f19-85fa-0fc9b5631f05` ↔ `d91762ec-99b4-4455-ab5f-f450745ec249`。released 预留 ordinal 1 → `08a553df-ae3d-4418-8925-686f49f87336` ↔ `7f9d4d83-5ce1-4d9d-99fc-85fe18c61f01`；ordinal 2 → `55d085aa-0463-43ac-ab37-26ffe2d4359a` ↔ `1ba54c8f-0322-4cef-b658-6d73fe198819`。
- 余额不变量：settled → ledger `available_minor=999960`、`reserved_minor=0`、`usage_receipt` 行数 1、实扣 `actual_minor=40`，`999960 + 0 + 40 = 1000000`（初始 CNY 1.00 = 1,000,000 minor）；released → `available_minor=1000000`、`reserved_minor=0`、`usage_receipt` 行数 0，合计 `1000000`。
- 一致性：`budget_attempt` 无对账行（anti-join）=0；`repair_key LIKE 'attempt:%'` 对账无明细=0；`budget_attempt`/`usage_reconciliation`/`budget_reservation` 租户不一致=0；`usage_reconciliation` 状态计数 `abandoned=4`；该两例后无 `recon:%` 遗留行。
- 网关内存/审计侧：F6 用例断言通过，表明 `gateway.attempt_records()` 的 `attempt_no=[1,2]`、审计 `model_gateway.attempt` 2 条；本轮 PASS 依据是上面的 M02 权威表行（不以内存/审计替代账本）。
- PENDING 口径未回归：`tests/integration/test_wp016_verify_m02_merged.py`（8 例，含取消→PENDING 断言 `usage_reconciliation` 恰 1 行 `pending`/`repair_key=recon:<rid>`、无 `budget_attempt`）在本次全套 integration 及定向 14 例中均通过。

## 5. 四轨全套实测（干净隔离库，真实 PG/Redis）

| 轨道 | 命令 | exit | 实测结果（passed / failed / skipped） | 用时 |
|---|---|---:|---|---|
| unit | `uv run pytest tests/unit -q`（不设 PG/Redis 变量） | **0** | **357 passed / 0 failed / 0 skipped**（1 warning：既有 StarletteDeprecationWarning） | 14.63s |
| security | `uv run pytest tests/security -q -m security`（不设 PG/Redis 变量） | **0** | **47 passed / 0 failed / 0 skipped** | 3.70s |
| contract | `uv run pytest -q -m contract`（不设 PG/Redis 变量） | **0** | **36 passed / 0 failed / 0 skipped**；478 deselected（详见下注） | 1.50s |
| integration | `uv run pytest tests/integration -q -m integration`（真实 PG/Redis /14） | **0** | **80 passed / 0 failed / 0 skipped**（1 warning：既有 StarletteDeprecationWarning） | 43.89s |

- **integration 的干净库前提**：先用独立脚本 `DROP DATABASE` + `CREATE DATABASE s01_migration_test_ds0027_a16`（`public` 表 0），Redis /14 `flushdb`（dbsize 0），再 `alembic upgrade head` exit 0 → `0005 (head)`，然后在 18:57:40–18:58:25 运行上述 integration 命令，**80 passed, exit 0**。
- 对照 DS-0026 @ `682ec93`：unit 355 → **357**（+2 = 新增 `tests/unit/test_ds0027_attempt_ledger.py` 2 例）；security 47 → **47**（不变）；contract 36 → **36**（不变；deselected 472→478 系新增 6 个非 contract 测试被收集后取消选择，非失败）；integration 74 passed + 2 failed → **80 passed**（+4 新增 `tests/integration/test_ds0027_attempt_reconciliation.py`，F6 两例 2 failed→2 passed）。A13 自报计数 357/47/36/80 与本次实测**逐项一致**。
- DS-0026 PASS 项无回归：四轨全绿并覆盖 TC-016-POS/NEG/SECURITY-2、M02-FUNC/EDGE、AD-1、原 40 失败闭环；另做定向复核（在全套 integration 之后同一库上）：
  - `uv run pytest tests/integration/test_wp016_verify_m02_merged.py tests/integration/test_wp016_f6_attempt_reconciliation.py tests/integration/test_ds0027_attempt_reconciliation.py -q -m integration` → **14 passed in 1.95s，exit 0**（8 + 2 + 4）。
  - `uv run pytest tests/unit/test_wp016_verify_m02_merged.py tests/unit/test_ds0027_attempt_ledger.py -q` → **4 passed in 0.30s，exit 0**（2 + 2）。
- AD-1：`uv run pytest 'tests/security/test_wp016_security.py::test_payload_content_absent_from_error_details' -q -m security` 连续 **30 个新进程**：**30/30 exit 0，每次 `1 passed`（共 30 passed / 0 failed）**，用时 0.29–0.41s。
- A10 透明记录的「已累积前轮数据的评审库上 `test_pg_persistence.py::test_pg_migration_upgrade_downgrade_upgrade` 失败」本轮**未复现**：从重新创建的空库（0 表）升级到 0005 后整套 integration 80 passed；随后在已累积数据的同库上重跑定向 14 例也 14 passed。按 A10 建议以干净库结论为准。

## 6. 静态门禁（实际命令 + exit）

| 命令 | exit | 实际结果 |
|---|---:|---|
| `uv run ruff check src tests tools` | **0** | `All checks passed!` |
| `uv run ruff check src tests tools migrations`（含候选新迁移） | **0** | `All checks passed!` |
| `uv run ruff format --check migrations/versions/0005_budget_attempt_reconciliation.py tests/integration/test_ds0027_attempt_reconciliation.py tests/unit/test_ds0027_attempt_ledger.py` | **0** | `3 files already formatted` |
| `uv run mypy` | **0** | `Success: no issues found in 48 source files` |
| `uv run python tools/check_comments.py` | **0** | 注释规范检查 PASS（模块/公开对象多行中文 Docstring，无伪注释/占位） |
| `uv run python tools/check_architecture.py` | **0** | 分层架构检查 PASS |
| `uv run python tools/check_secrets.py` | **0** | 密钥扫描 PASS（未发现硬编码密钥） |
| `uv run python tools/validate_starter.py --self-test` | **0** | `Negative fixture checks: 4`；Static package PASS（modules=27, phases=13, work_packages=78, steps=156, requirements=150, cases=368, gates=17；仅规格静态校验） |

## 7. 新缺陷 / 观察 / BLOCKED

| 编号 | 类型 | 内容 | 状态/归属 |
|---|---|---|---|
| F6-DS0026-01 | 原唯一开放缺陷 | 本轮整改后在候选 `906e4ca` 上复验通过：F6 两例 2 passed；真实 PG 中 2 条 reservation、4 条 `budget_attempt`/`usage_reconciliation(abandoned)` 一一对应，ordinal/outcome/recorded_at 齐全 | **闭环（复验确认）** |
| — | 新缺陷 | 无。四轨 0 failed、0 skipped，静态门禁全 PASS，无新增非预期失败 | — |
| OBS-R2-01（承接 A10 非阻断建议，不改代码） | 观察 | `usage_reconciliation.status` 复用 `pending`/`abandoned` 字面量，建议数据字典写明 `abandoned` 不是欠费/待修复；未来 repair 扫描应只选 `pending` | 非阻断；本轮只做复验未改实现 |
| OBS-R2-02（承接 A10） | 观察 | 仅人工直插造成的「有 attempt 对账行但无 `budget_attempt` 明细」半态再调 `record_attempt` 会返回 False、不补明细/不报错（正常同事务写路径不能产生该半态；A13 回滚测试与独立事务探针已证实无半写） | 非阻断 |
| OBS-R2-03（承接 A10） | 观察 | 同 `(reservation_id, ordinal)` 不同 outcome 的重放返回 False、保留首值（已文档化「先登记者权威」）；当前网关正常路径 ordinal 单调递增 | 非阻断 |
| OBS-R2-04（承接 A10） | 观察 | outcome `.strip()` 后上限 64；未来网关若产生更长 reason，`ValueError` 会从钩子回调抛出（当前网关 reason 均 ≤29，不变）；扩宽时需同步列宽与错误类型 | 非阻断/未来事项 |
| OBS-R2-05（承接 A10） | 观察 | attempt 行 `usage_reconciliation.created_at` 取服务时钟（`recorded_at` 同源），`budget_attempt.created_at` 取 DB now，pending 行 created_at 取 DB now；跨类型排序勿混用 | 非阻断 |
| BLK-IN02 | **BLOCKED（未变）** | TC-016-MODEL-1 真实 provider 轨：IN02 未授权/未提供合同等，**未真实外发、未付费**；本轮仅 `httpx.MockTransport`/本地回环，不伪造 MODEL 证据 | 保持 BLOCKED；不阻塞本工程复验 |

## 8. 改动面 / 提交 / 证据路径

- 复验起点候选 `906e4ca` 之上，本分支**仅新增** `evidence/step-032-wp-016-verification-r2.md`；未改 `src/**`、`migrations/**`、任何测试断言（含 F6 两例/既有 WP-015/WP-016）、未改 `uv.lock`/`pyproject.toml` 或冻结文件、未写 `execution/LEDGER.json` 或 `HANDOFF.md`。
- 提交后核对：`git diff --name-status 682ec93..HEAD` = 候选 7 files + 本证据 1 file（共 8）；对全部冻结路径 `git diff --name-only 682ec93..HEAD -- …` 仍为空；`git status --porcelain` 空。
- 原始命令日志（A16 交付目录，非仓库）：`workspace/ds/A16-automation-qa/deliverables/DS-0027/logs/` —— 关键文件：`01-alembic-heads.log`、`02-alembic-upgrade-fresh.log`、`02-schema-after-upgrade.log`、`03b-downgrade-0004.log`、`03b-schema-after-downgrade-safe.log`、`03b-upgrade-0005.log`、`04-f6-reverify.log`、`04-f6-db-evidence.json`、`05-unit.log`、`06-security.log`、`06-contract.log`、`07-reset-clean-db.log`、`08-integration-full-clean.log`、`09-targeted-integration.log`、`09-targeted-unit.log`、`10-*.log`、`11-*.log`、`12-ad1-30x.log`、`14-constraint-probe.log`。
- 辅助脚本说明：一次在 downgrade 后直接跑 `inspect_schema.py` 的辅助快照因脚本假设 `budget_attempt` 仍存在而报 `UndefinedTable`（exit 1）；随即改写为 tolerate 缺表版本 `inspect_downgrade_safe.py` 重跑 exit 0，并用两次完整 downgrade→upgrade 证实往返成功。该失败来自辅助查询脚本，不是产品/测试失败；产品相关命令与断言的实际退出码/计数均如上。

## 9. 结论与建议

**STEP-032 复验 PASS。** 在候选 `906e4cac103dce3edb3f168336a5539be7359607` 上：F6 两例 2 passed（真实 PG 独立回查 ordinal/outcome/recorded_at 与双重对账行齐全）、`alembic heads`=`0005 (head)` 唯一且全新空库往返成功、四轨 357/47/36/80 全绿 0 failed 0 skipped、静态门禁全 PASS、冻结/`uv.lock` 零改动、工作树干净；未发现新缺陷；IN02 保持 BLOCKED。

**建议 STEP-032 进入 A04·DS 独立验收。**（本复验为 A16 工程复验，不替代 A04 最终发布验收。）
