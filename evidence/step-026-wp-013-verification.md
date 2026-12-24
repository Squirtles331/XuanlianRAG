# DS-0004｜STEP-026 WP-013 可信身份与授权验证

- 执行者：A16·DS 自动化测试
- 派发：A02·DS 项目管理（依 A01·DS 任务 DS-0003 授权）
- 时间：2026-12-24（UTC+08:00）
- 结论先行：**STEP-026 建议 state = FAIL**（离线 POS 与真实 PG 集成通过；NEG 与 SECURITY 轨暴露 3 类实现缺陷 → FAIL；E2E 轨 BLOCKED）。本轮仅写验证测试与证据，未修改业务实现。

## 1. 环境指纹

| 项 | 值 |
|---|---|
| 基线 | `feat/ds-DS-0002-ledger-backfill` @ `40f0ddb0faf5ad3a801284df91a9bbe6fb39a8c2`（父 `51c91ac`） |
| 工作分支 | `feat/ds-DS-0004-step-026-wp-013-verify`（自 40f0ddb 拉出） |
| worktree | `…/ds/A16-automation-qa/worktrees/DS-0004`（自建，未复用他人） |
| Python / uv | 3.14.5 / 0.11.20 |
| 测试栈 | pytest 9.2.0、ruff 0.17.8、mypy 2.5.0、alembic 1.20.1 |
| DB 栈 | SQLAlchemy 2.1.10、psycopg 3.3.10、redis(客户端) 8.2.1 |
| 真实环境 | PostgreSQL 16.14 `localhost:5432`（实测可达，`SHOW server_version`=16.14）；Redis server 5.0.14.1 `localhost:6379/0`（实测可达） |
| 隔离库 | `s01_migration_test`（`INDUSTRIAL_TEST_PG_URL`/`INDUSTRIAL_DATABASE_URL` 同指；`INDUSTRIAL_TEST_REDIS_URL` 指向 db0） |

环境漂移说明（非产品缺陷）：仓库文档旧值 54329/6399 未监听，实测为 5432/6379；Redis 服务端为 5.0.14.1（RESP2，客户端自动回退）。执行统一设 `UV_NO_SYNC=1`、`PYTHONUTF8=1`。

## 2. 改动清单

| 路径 | 变更 | 归属轨 / 对应 Case |
|---|---|---|
| `tests/unit/test_wp013_identity.py` | 新增 | OFFLINE · TC-013-POS / TC-013-NEG |
| `tests/security/test_wp013_security.py` | 新增 | SECURITY · TC-013-SECURITY-2 |
| `tests/integration/test_wp013_identity.py` | 新增 | INTEGRATION · TC-013-INTEGRATION-1（真实 PG） |
| `evidence/step-026-wp-013-verification.md` | 新增 | 本证据 |

未改 `src/**`、`pyproject.toml`、`uv.lock`、`tests/integration/test_s02_platform.py` 及任何冻结文件；未改 LEDGER/HANDOFF。

## 3. 命令与退出码

| 命令 | 退出码 | 结果 |
|---|---:|---|
| `uv sync --frozen` | 0 | 建 .venv，装 93 包，Python 3.14.5（锁文件未改写） |
| `uv run alembic upgrade head` | 0 | 已在 head（PostgresqlImpl，事务 DDL） |
| `uv run pytest tests/unit -q` | 1 | **127 passed, 5 failed**, 1 warning |
| `uv run pytest tests/security -q -m security` | 1 | **6 passed, 2 failed** |
| `uv run pytest tests/integration -q -m integration` | 0 | **21 passed**, 1 warning |
| `uv run ruff check src tests tools` | 0 | 首跑 1 处 RUF059（未用解包变量）→ 修正后 All checks passed |
| `uv run mypy` | 0 | 40 source files，0 issues |
| `uv run python tools/check_comments.py` | 0 | PASS |
| `uv run python tools/check_architecture.py` | 0 | PASS |
| `uv run python tools/check_secrets.py` | 0 | PASS |
| `uv run python tools/validate_starter.py --self-test` | 1 | 4 负例通过，但 `FAIL: G-S02-E用例未通过`（见 §6 台账观察） |
| `git status --porcelain` | 0 | 仅 3 个新测试文件（未跟踪） |
| `git diff 40f0ddb -- uv.lock` | — | 空（锁文件零改动） |

## 4. Case ↔ 测试映射与逐项结论

### TC-013-POS（OFFLINE，工程必需）→ 判定 **PASS**
`tests/unit/test_wp013_identity.py`，4/4 通过：
- `test_pos_valid_claim_verified_with_revision`：合法声明验证通过，主体/租户/`policy_revision` 正确。
- `test_pos_acl_intersection_allowed_with_revision`：角色∩ACL 求交放行并携带版本。
- `test_pos_delegation_valid_subset_resolves_grantee`：合法子集委托解析为受托主体（不提权）。
- `test_pos_egress_requires_and_satisfies_egress_permission`：持有 EGRESS 位主体外发放行（权限端口正向）。

### TC-013-NEG（OFFLINE，工程必需）→ 判定 **FAIL**
`tests/unit/test_wp013_identity.py`，24 通过 / **5 失败**：
- 伪造 claim（签名/未知 kid/篡改/issuer/audience/过期/缺失必需/畸形类型）：畸形类型 4 项 **失败**（裸 ValueError），其余通过。
- 跨 tenant/id（claim 租户/ACL 条目/委托跨租户/supervisor 绕权/主体委托标识错配）：`grantor_id` 错配 **失败**（未拒绝），其余通过。
- 权限降级/撤权（`policy_revision` 变更、角色降级、jti 撤销重放、过期主体、过期委托、委托提权、旧对象版本重放、EGRESS/READ 分离）：全部通过。

### TC-013-INTEGRATION-1（INTEGRATION，工程必需）→ 判定 **PASS**
`tests/integration/test_wp013_identity.py`（真实 PostgreSQL，3/3 通过）：
- `test_wp013_revocation_persisted_rejects_replay`：`revocation_event` 真实落库后，重放同一 `jti` 被拒（`REVOKED`）。
- `test_wp013_resource_acl_row_default_deny_tenant_scope`：`resource_acl` 真实行加载评估；授权内放行、未授权默认拒绝、跨租户隔离。
- `test_wp013_audit_masked_persisted_tenant_isolated`：审计原语脱敏后入库；同租户可读、跨租户为空、无 secret。

### TC-013-SECURITY-2（SECURITY，工程必需）→ 判定 **FAIL**
`tests/security/test_wp013_security.py`（真实执行，6 通过 / **2 失败**）：
- 通过：伪造签名 fail-closed、jti 撤销重放、`policy_revision` 降级重放、supervisor 跨租户、EGRESS/READ 分离、审计脱敏。
- **失败**：`test_security_malformed_claim_no_raw_exception`（畸形 claim 抛裸异常）；`test_security_denial_auto_audited`（拒绝路径不自动审计）。

### TC-013-E2E-3（E2E，非工程必需但正式必需）→ 判定 **BLOCKED**
前提 `IN01`（真实 Java issuer/audience/claims/credential/RBAC 契约与测试环境）当前 `NOT_PROVIDED`；不得伪造真实 issuer/凭据/审批。未标 PASS/NA/NOT_RUN 了事。

## 5. 缺陷清单（仅测试暴露，未改实现，交 A01/A03 裁定）

| # | 严重度 | 位置 | 现象 | 影响 / 依据 |
|---|---|---|---|---|
| DEF-1 | 高（安全） | `src/industrial_ai/platform/security/identity.py:97,103,110,114` | 畸形 claim（`sub`/`tenant` 非 UUID、`policy_revision` 非整数、`exp` 非数值）抛未处理 `ValueError`/`TypeError`，而非 fail-closed `DomainError(AUTH_INVALID)` | 违反 M01-R02「错误以统一 TypedError 返回」；异常冒充「拒绝」，非可诊断 fail-closed |
| DEF-2 | 高（安全/提权） | `src/industrial_ai/platform/security/identity.py:118-155` | `resolve_delegation` 未校验 `delegation.grantor_id == grantor.principal_id`，标识错配仍按传入（可能更高权限）grantor 动作集校验 | 主体/委托标识错配存在提权风险 |
| DEF-3 | 高（合规/验收口径） | `src/industrial_ai/platform/security/acl.py`、`identity.py`、`audit.py` | 拒绝路径仅 `raise DomainError`，不自动调用 `AuditWriter.record`；仅调用方显式 record 才产生审计 | 验收口径「任何未授权读取/动作拒绝且审计」未满足（不得以「手工 record 一条」冒充自动审计） |

相邻观察（WP-014，本轮仅标注）：`egress.py` 模块 docstring 声称「所有拒绝与放行经 AuditWriter 记录」，但代码未调用 `AuditWriter`（同属「拒绝不自动审计」缺口族）。

## 6. BLOCKED 项

1. **TC-013-E2E-3**：IN01 `NOT_PROVIDED` → BLOCKED（不得伪造真实 issuer/凭据/审批/数据）。
2. **worker 消费侧重放**：查证 `src/industrial_ai/infrastructure/queue.py` 与 `src/industrial_ai/bootstrap/worker.py`，S02 当前仅装配传输与队列基元，**Celery 任务与 worker 消费在 S03（M09）才接线**，真实 worker 端到端重放当前无可测目标 → **BLOCKED/未验证（待 S03/M09）**。未造假 worker/mock 顶替；已保留权限原语级重放验证结果（jti 撤销重放、`policy_revision` 降级重放、过期主体/旧对象版本重放均被拒），不表述为真实 worker 端到端通过。

## 7. 台账观察（非本轮引入，需 A01/A02 裁定）

`validate_starter.py --self-test` 报 `FAIL: G-S02-E用例未通过`（exit 1）。原因：基线 40f0ddb 台账预置 `G-S02-E=PASS`（commit 回填），但其 `required_cases`（TC-013…TC-018 系列）在台账仍为 `NOT_RUN`，validator 的「PASS 门禁须全数用例 PASS」规则判定不一致。本轮未改 LEDGER；该一致性需 A01/A02 结合本轮 Case 实际结果处理。

## 8. 冻结文件零改动核对

`git diff 40f0ddb --stat -- specs execution PACKAGE_MANIFEST.sha256 pyproject.toml` 为空；`git diff 40f0ddb -- uv.lock` 为空；`git status --porcelain` 仅 3 个新测试文件。`specs/**`、`execution/EXECUTION_GRAPH.json`、`REQUIREMENTS.json`、`TEST_CASES.json`、`phases/**`、`PACKAGE_MANIFEST.sha256`、`LEDGER.json`、`HANDOFF.md` 均未改动。

## 9. 脱敏输出摘录

```text
# pytest tests/unit -q（关键失败）
FAILED tests/unit/test_wp013_identity.py::test_neg_malformed_claim_fail_closed[sub-not-a-uuid]
FAILED tests/unit/test_wp013_identity.py::test_neg_malformed_claim_fail_closed[tenant-not-a-uuid]
FAILED tests/unit/test_wp013_identity.py::test_neg_malformed_claim_fail_closed[policy_revision-not-an-int]
FAILED tests/unit/test_wp013_identity.py::test_neg_malformed_claim_fail_closed[exp-not-a-number]
FAILED tests/unit/test_wp013_identity.py::test_neg_delegation_grantor_mismatch_rejected
5 failed, 127 passed, 1 warning in 10.37s
E   ValueError: badly formed hexadecimal UUID string   # identity.py:110
E   ValueError: invalid literal for int() ...          # identity.py:114
E   ValueError: could not convert string to float ...  # identity.py:97
E   Failed: DID NOT RAISE DomainError                 # grantor 错配未拒绝

# pytest tests/security -q -m security
FAILED tests/security/test_wp013_security.py::test_security_malformed_claim_no_raw_exception
FAILED tests/security/test_wp013_security.py::test_security_denial_auto_audited
2 failed, 6 passed in 0.19s
E   assert () != ()   # AuditWriter.events() 为空 → 拒绝未自动审计

# pytest tests/integration -q -m integration
21 passed, 1 warning in 34.19s

# ruff check src tests tools
All checks passed!

# mypy
Success: no issues found in 40 source files
```

## 10. 自检结论

离线 POS 与真实 PG 集成轨通过；NEG/SECURITY 轨因 DEF-1/DEF-2/DEF-3 暴露真实失败（失败断言均保留，未改 skip/xfail/弱断言）。E2E 轨与 worker 消费侧重放按 BLOCKED 如实记录。**自检不通过，STEP-026 建议 FAIL**，最终由 A04 独立复核、A01/A02 裁定整改与台账。
