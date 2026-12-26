# DS-0036 R1｜DS-0034 STEP-034 WP-017 复验（Embedding 及 Reranker）

- 执行者：A16·DS 自动化测试（A02·DS 项目管理派发，依 A01 RUL-20261226-001 / DS-0036）
- 复验时间：2026-12-26 09:10–09:35（UTC+08:00）
- 复验对象：`feat/ds-DS-0036-step-033-wp-017-remediation-r1` @ `3811985bedef38149973015c8c792182b33bf1d3`
  （`299cf0b` → `f0c60913230bb1b42364cadd0330fbb8359b9a2e` D-034-01 → `3811985b…` D-034-02）
- 首轮（FAIL）记录保留在 `evidence/step-034-wp-017-verification.md`，**未改动**；A16 首轮 5 个测试/helper 文件亦**原样未改**。

## 0. 结论先行

- **建议：DS-0034 STEP-034 复验 PASS（工程复验通过，供 A02/A15/A17/A18/A04 后续审核）**；
  **不宣称最终 PASS / ENGINEERING_PASS**（未经 A15/A17/A18 审核与 A04 验收签发），不写 LEDGER/HANDOFF。
- **D-034-01、D-034-02 闭环**：两条首轮失败断言在**未做任何修改**的情况下**原样转绿**：
  - `tests/security/test_wp017_verify_security.py::test_m03_edge_quota_rejected_concurrent_call_must_not_release_outer_slot`
    → **1 passed**（首轮实际 `third=SUCCESS`，本轮 `second/third` 均 `QUOTA_EXCEEDED`）
  - `tests/integration/test_wp017_verify_integration.py::test_tc017_integration_2_pinned_price_revision_pg_reservation_and_receipt`
    → **1 passed**（首轮 reservation `price_revision=2 / reserved_minor=400`，本轮 `price_revision=1 / reserved_minor=200`）
- **四轨最终（真实执行）**：unit **534 passed**、security **74 passed**、contract **73 passed**、
  integration **98 passed**；**0 failed / 0 skipped**，四轨退出码均 0。
- **5 个工程必需 Case 全部复验 PASS**：TC-017-POS、TC-017-NEG、M03-FUNC、M03-EDGE、TC-017-INTEGRATION-2。
  **TC-017-MODEL-1 = BLOCKED**（IN02：真实 Embedding provider 仅方向 ModelScope、LLM 仅方向阿里云百炼
  Qwen 系列，其余 NOT_PROVIDED；未发真实外网/付费调用，未造真实 provider 证据）。
- 静态/构建全 PASS：ruff、mypy(49)、check_comments、check_architecture、check_secrets、
  validate_starter --self-test、`uv build`（产物 gitignored，未提交）。
- A16 首轮 6 个 verification 文件相对 `299cf0b` **零改动**；相对 `299cf0b` 的整改 diff 仅 6 文件
  （4 src + 2 新增整改 unit 测试）；冻结域/锁/迁移零改动；提交后工作树清洁。

## 1. 工作副本 / 分支 / 提交链 / 范围核对

| 项 | 值 |
|---|---|
| worktree | `C:\Users\s\Doubao\chats\2026-12-22\new-chat\enterprise-agent-team\workspace\ds\A16-automation-qa\worktrees\DS-0034` |
| 复验分支 | `feat/ds-DS-0034-step-034-wp-017-reverify-r1`（自 `3811985b…` 新建；保留原 `feat/ds-DS-0034-step-034-wp-017-verify` @299cf0b 未动） |
| 复验起点 HEAD | `3811985bedef38149973015c8c792182b33bf1d3` |
| 本复验提交 | 分支 HEAD（仅新增本证据 `evidence/step-034-wp-017-verification-r1.md`；SHA 见回传 A02） |
| 提交前状态 | `git status --porcelain` 空（HEAD=299cf0b 时 clean；switch 后 clean） |
| 首轮验证提交 | `299cf0b86926ddc6d16421853f4c72c65db1254b`（`test(ds-DS-0034): STEP-034 WP-017 独立验证测试与证据`） |

父链核对（`git log --format="%H %P %s"` 与 `git merge-base --is-ancestor` 均 exit 0）：

```
3811985bedef38149973015c8c792182b33bf1d3  f0c60913230bb1b42364cadd0330fbb8359b9a2e  fix(ds-DS-0036): D-034-02 预占钉住画像 price_revision
f0c60913230bb1b42364cadd0330fbb8359b9a2e  299cf0b86926ddc6d16421853f4c72c65db1254b  fix(ds-DS-0036): D-034-01 配额 acquire 被拒不得释放外层槽位
299cf0b86926ddc6d16421853f4c72c65db1254b  3ab035e6b9e3521a30ae2b55fd14e0011936d919  test(ds-DS-0034): STEP-034 WP-017 独立验证测试与证据
3ab035e6b9e3521a30ae2b55fd14e0011936d919  fe4ec643…  docs(ds-DS-0031): STEP-033 WP-017 实施证据
```

`299cf0b..3811985` diff 仅 6 文件（`git diff --name-only`）：

- `src/industrial_ai/platform/model_gateway/gateway.py`（D-034-01：A09，commit f0c6091）
- `tests/unit/test_wp017_remediation_quota.py`（新增 3 测：A09）
- `src/industrial_ai/platform/model_gateway/governance.py`（D-034-02：A13，commit 3811985；相对 f0c6091）
- `src/industrial_ai/platform/resources/budget.py`（A13）
- `src/industrial_ai/platform/resources/ledger.py`（A13）
- `tests/unit/test_wp017_remediation_price_revision.py`（新增 4 测：A13）

核对结果：

| 核对项 | 命令 | 结果 |
|---|---|---|
| A16 6 个 verification 文件未改 | `git diff 299cf0b..3811985 --name-only -- evidence/step-034-wp-017-verification.md tests/unit/test_wp017_verify_core.py tests/unit/_wp017_verify_support.py tests/contract/test_wp017_verify_contract.py tests/security/test_wp017_verify_security.py tests/integration/test_wp017_verify_integration.py` | **空（0 文件）** |
| 冻结域/锁/迁移零改动 | `git diff 299cf0b..HEAD --name-only -- specs execution PACKAGE_MANIFEST.sha256 pyproject.toml uv.lock tests/conftest.py migrations` | **空（0 文件）** |
| 祖先完整 | `git merge-base --is-ancestor` 对 3811985 / f0c6091 / 299cf0b / 3ab035e / 60f3f21 | 全部 exit 0 |
| A09 修复未被 A13 commit 回退 | `git diff --name-only f0c6091..3811985` | 仅 governance.py / budget.py / ledger.py + test_wp017_remediation_price_revision.py（**gateway.py 不在其中**） |
| 首轮记录未改 | 旧 evidence、旧 5 测试文件与 299cf0b 内容一致（diff 空） | 保持 FAIL 历史 |

### 1.1 整改根因修复确认（代码核对）

**D-034-01（配额槽位误释放）— gateway.py（f0c6091）**
- `_invoke_once`：新增 `quota_acquired = False`（L545）→ `quota_acquire` 成功后 `quota_acquired = True`（L552）
  → `finally` 仅 `if quota_acquired: self._policy.quota_release(...)`（L606）。acquire 抛
  `QUOTA_EXCEEDED/RATE_LIMIT` 时不再调用 release，不触碰外层在途计数。
- `ModelStream._stream_attempt`（流式路径）做同样修复：L1474/L1483/L1660（`quota_acquired` 标记 +
  `if quota_acquired` 条件释放）。正常成功/失败后的释放语义保持不变（acquired=True 才释放）。
- 覆盖测试（A09 新增，unit 全量运行中）：`test_invoke_quota_acquire_rejected_never_releases_outer_slot`、
  `test_invoke_quota_acquire_success_releases_exactly_once`、`test_stream_quota_acquire_rejected_never_releases_outer_slot`。

**D-034-02（预占未钉住画像 price_revision）— governance.py/budget.py/ledger.py（3811985）**
- `StandardGovernancePort._reserve` 调 `self._budget.reserve(...)` 时新增传
  `price_revision=profile.price_revision`（governance.py L246）。
- `PriceRegistry` 新增 `cost_of_revision(model_profile_id, revision, input, output)`（budget.py L129）：
  经 `revision()` 精确取价（未知/未生效/过期 → PRICE_UNKNOWN fail-closed，不产生零成本预占）；
  `cost_of` 改为内部调用它（保持既有 current() 语义）。
- `BudgetService.reserve(..., price_revision: int | None = None)`（budget.py L348）与
  `PgBudgetService.reserve(..., *, price_revision: int | None = None)`（ledger.py L669）：
  给定 revision 则用 `cost_of_revision` 计价（ledger.py L681）并把该 revision 写入
  `BudgetReservation.price_revision`；None 时维持既有 `current()` 行为（向后兼容）。
- 覆盖测试（A13 新增，unit 全量运行中）：`test_inmemory_reserve_pins_profile_price_revision_when_multiple_effective`、
  `test_inmemory_reserve_without_pinned_revision_keeps_current_semantics`、
  `test_inmemory_reserve_unknown_or_expired_pinned_revision_fail_closed`、
  `test_governance_reserve_passes_profile_price_revision_to_budget`；另 A16 首轮原失败集成断言
  （真实 PG；含 response cost/receipt actual 与 reservation 同为 rev1 口径）转绿佐证。

## 2. 两条原失败断言（未改测试，原样转绿）

命令 1（离线 security，真实 RateLimiter）：
```
uv run pytest tests/security/test_wp017_verify_security.py::test_m03_edge_quota_rejected_concurrent_call_must_not_release_outer_slot -q -m security
→ 1 passed in 0.30s   （exit 0）
```
首轮同测试 FAIL（`[('second','QUOTA_EXCEEDED'),('third','SUCCESS')]`）；本轮断言 `['second','third'] 均 QUOTA_EXCEEDED` 通过，
即：外层在途（concurrency_limit=1）时，被拒调用不得释放外层槽位，第三个并发调用仍被拒绝（`len(requests)==1`）。

命令 2（真实 PG 集成 + 本地真实 HTTP）：
```
uv run pytest tests/integration/test_wp017_verify_integration.py::test_tc017_integration_2_pinned_price_revision_pg_reservation_and_receipt -q -m integration
→ 1 passed in 1.05s   （exit 0）
```
首轮同测试 FAIL（reservation `price_revision=2`、`reserved_minor=400`）；本轮通过
（`price_revision=1`、`reserved_minor=200`、receipt `actual_minor=20`、cost `0.00002 CNY`）；PG 抽样见 §5。

## 3. 首轮全部 A16 独立验证测试 + 四轨最终结果（真实执行）

### 3.1 A16 独立验证测试复跑（200 项：首轮 198 passed + 2 failed → 本轮 200 passed）

```
uv run pytest tests/unit/test_wp017_verify_core.py tests/contract/test_wp017_verify_contract.py tests/security/test_wp017_verify_security.py -q -m "unit or contract or security"
→ 189 passed in 0.49s   （exit 0）

uv run pytest tests/integration/test_wp017_verify_integration.py -q -m integration
→ 11 passed in 6.89s   （exit 0）
```
（189 = 首轮 unit 146 + contract 25 + security 18；11 = 首轮 integration 11；合计 200 passed。
原 2 条失败测试文件相对 299cf0b 零改动，见 §1。）

### 3.2 四轨最终（全量，非挑选）

| 命令 | 退出码 | 实测（原始输出摘录） | 参考（派单口径） |
|---|---:|---|---|
| `uv run pytest tests/unit -q`（离线，未设 PG/Redis） | 0 | `534 passed, 1 warning in 14.55s` | 527→+A09 3 +A13 4 = 534 ✓ |
| `uv run pytest tests/security -q -m security`（离线） | 0 | `74 passed in 3.90s` | 74 ✓ |
| `uv run pytest -q -m contract`（离线） | 0 | `73 passed, 700 deselected, 1 warning in 1.05s` | 73 ✓ |
| `uv run pytest tests/integration -q -m integration`（PG 隔离库 + Redis db3） | 0 | `98 passed, 1 warning in 55.03s` | 98 ✓ |

四轨均 **0 failed / 0 skipped**。新测试（A09 3 + A13 4 + A16 200）与既有测试全部在同一全量运行中。

### 3.3 回归（既有 12 例 defect/F6/AD-1）

```
uv run pytest <wp015_verify integration 3 例> tests/integration/test_wp016_f6_attempt_reconciliation.py(2) <wp016_security::test_payload_content_absent_from_error_details> <wp015_remediation unit 4 例> <wp015_verify unit 2 例> -q -m "unit or integration or security"
→ 12 passed in 0.88s   （exit 0）
```
（unit 全量 534 与 integration 全量 98 已同时覆盖 WP-016 关键用例、WP-017 首轮 11 例集成与 A09/A13 新测。）

## 4. 静态 / 构建 / 冻结核对（真实执行）

环境：Python 3.14.5；uv 0.11.20；PostgreSQL 16.14；`UV_NO_SYNC=1`、`PYTHONUTF8=1`。

| 命令 | 退出码 | 实测输出摘录 |
|---|---:|---|
| `uv run ruff check src tests tools migrations` | 0 | `All checks passed!` |
| `uv run mypy` | 0 | `Success: no issues found in 49 source files` |
| `uv run python tools/check_comments.py` | 0 | `注释规范检查 PASS（模块/公开对象多行中文 Docstring，无伪注释/占位）` |
| `uv run python tools/check_architecture.py` | 0 | `分层架构检查 PASS（…）` |
| `uv run python tools/check_secrets.py` | 0 | `密钥扫描 PASS（未发现硬编码密钥；secret 均经外部注入引用）` |
| `uv run python tools/validate_starter.py --self-test` | 0 | `Negative fixture checks: 4`；`Static package PASS | modules=27 | phases=13 | work_packages=78 | steps=156 | requirements=150 | cases=368 | gates=17` |
| `uv build` | 0 | `Successfully built dist\industrial_ai-0.1.0.tar.gz`（4064549 bytes）与 `dist\industrial_ai-0.1.0-py3-none-any.whl`（142115 bytes）；`dist` 命中 `.gitignore:131:**/dist/`，**未提交**（不新增依赖、不改锁） |
| `git diff 299cf0b..HEAD --name-only -- specs execution PACKAGE_MANIFEST.sha256 pyproject.toml uv.lock tests/conftest.py migrations` | 0 | **空** |
| `git status --porcelain`（提交后） | 0 | **空**（复验提交仅新增本证据文件） |

环境隔离：本任务新建 **`s01_migration_test_ds0034_r1`**（初始 0 表）→ `alembic upgrade head` exit 0
（0001→0005）→ `alembic current`=`0005 (head)`（单 head；24 表；`alembic_version`=0005）。
Redis 使用执行前实测 `DBSIZE=0` 的 **db3**（未用 /12–/15、未动他人库）；集成轨全量执行 + probe 后
db3 `DBSIZE=3`（`celery`、`_kombu.binding_permanent.celery`、`_kombu.binding.celery`，既有测试应用
写入的本任务隔离库）。未触碰共享 `s01_migration_test`、A09 `s01_migration_test_ds0031`、A13
`s01_migration_test_ds0036` 及首轮 `s01_migration_test_ds0034`。

## 5. 本轮真实 PG 抽样（r1 隔离库，修复后实测）

**D. D-034-02 修复复核（画像 price_revision=1；同时有效 rev1=0.002 / rev2=0.004；usage=10 tokens）**
- tenant `91d46c3b-fd55-4589-947e-ef987675a2c8`
- 响应 `cost=("0.00002","CNY")`, `price_revision=1`
- budget_reservation `0e568257-c78b-4c50-b826-597281401505`：`status=settled`、**`reserved_minor=200`、
  `price_revision=1`**（首轮同场景为 400 / 2 → 已修复）、`worst_case_tokens=101`
- usage_receipt `fb56ff80-22e4-4564-9c97-6e14441cdaf3`：`actual_minor=20`、`currency=CNY`、`status=settled`
- 余额：`available=999980, reserved=0, spent=20`

**A. Embedding 批量成功（3 条输入，usage.prompt_tokens=30，rev1）**
- tenant `5aebde58-857d-49f0-b255-51d52c7fabde`
- budget_reservation `e51ef5ed-dd89-4b76-9cf6-4ec5b30cf5eb`：`settled`、`reserved_minor=200`、`price_revision=1`、`worst_case_tokens=101`
- usage_receipt `0ebbbb54-9fe1-4e2a-a3b3-0200a1caa4ad`：`actual_minor=60`、`CNY`、`settled`
- 余额：`available=999940, reserved=0, spent=60`（和=1,000,000 minor）

**C. 维度错误 → released（真实 HTTP 向量 2 维 ≠ 画像 4 维，EMBED_SPACE_MISMATCH）**
- tenant `ddd38833-776e-49c1-b934-99529b393273`
- budget_reservation `b636e7a9-5b68-4f42-8556-044bd1fde074`：`released`、`reserved_minor=200`、`price_revision=1`
- usage_receipt：0 行；余额 `available=1000000, reserved=0, spent=0`

> 抽样为 r1 隔离库真实行回查（全新 uuid4 租户，不清理既有行）；首轮样本（s01_migration_test_ds0034）
> 保留在旧 evidence，可对照修复前后（reserved_minor 400/rev2 → 200/rev1）。

## 6. 五个工程必需 Case 复验结论（应全 PASS；TC-017-MODEL-1 BLOCKED）

| Case | 轨 | 首轮 | 本轮复验 | 依据 |
|---|---|---|---|---|
| TC-017-POS | OFFLINE | PASS | **PASS** | A16 unit 146 项全过（case POS 部分）；四轨 unit 534 passed |
| TC-017-NEG | OFFLINE | PASS | **PASS** | A16 unit 146 项全过（case NEG 部分）；429/401/403/5xx/取消/跨空间/降级边界 |
| M03-FUNC | CONTRACT | PASS | **PASS** | A16 contract 25 项全过；四轨 contract 73 passed |
| M03-EDGE | SECURITY | FAIL（D-034-01） | **PASS** | 首轮唯一失败断言转绿；security 74 passed；配额并发/429/401/403/断流/取消/脱敏全过 |
| TC-017-INTEGRATION-2 | INTEGRATION | FAIL（D-034-02） | **PASS** | 首轮唯一失败断言转绿；integration 98 passed；真实 HTTP+PG 预占/结算/回执/attempt/对账/回退全过 |
| TC-017-MODEL-1 | MODEL（IN02） | BLOCKED | **BLOCKED** | IN02 未提供真实获批 Embedding/Reranker provider；无真实外发/付费/真实 provider 证据；**未以工程轨冒充** |

| A16 首轮验证文件（均未改动，本轮全过） | 项数 | 本轮 |
|---|---:|---|
| `tests/unit/test_wp017_verify_core.py` | 146 | 146 passed |
| `tests/contract/test_wp017_verify_contract.py` | 25 | 25 passed |
| `tests/security/test_wp017_verify_security.py` | 18 | 18 passed（含原失败 1 项转绿） |
| `tests/integration/test_wp017_verify_integration.py` | 11 | 11 passed（含原失败 1 项转绿） |
| 合计 | **200** | **200 passed** |

## 7. 遗留观察（首轮已记录，本轮未改变，不阻断复验）

1. `PriceRegistry.revision/current` 抛出的 PRICE_UNKNOWN 为纯 `DomainError`（无 details/correlation_id）——
   WP-016 既有口径；本轮整改未涉，不影响本复验结论，供 A04 参考。
2. `rerank_with_degradation` 的路由/预校验失败在 invoke 的 try 之外，不写 `rerank_blocked`；合法请求的
   治理拒绝与外部失败均写（首轮已验证）。是否要求补记请 A02/A04 裁定。
3. Embedding 画像缺省 metric 归一 `cosine`（WP-016 兼容取舍）仍保留；边界按首轮口径验证通过。
4. 真实 provider 无证据（IN02 NOT_PROVIDED）；真实 API 三类/流式真实行为仍属 MODEL 轨，保持 BLOCKED。
5. 本次仅改/新增 A16 证据文件；未修改 A09/A13 修复或其测试、未改 A16 首轮断言、未写 LEDGER/HANDOFF、
   未 push/merge/动 master 或任何他人 worktree。

## 8. 复验判定

- **DS-0034 STEP-034 复验：PASS（建议值；非最终 PASS/ENGINEERING_PASS，待 A15/A17/A18 审核与 A04 验收签发）**。
- D-034-01、D-034-02 均已闭环（原失败断言原样转绿 + 根因修复经代码核对与真实 PG 抽样确认）；
  四轨 0 failed / 0 skipped；静态/构建/冻结核对全通过。
- **TC-017-MODEL-1 继续 BLOCKED（IN02 NOT_PROVIDED）**，不宣称整体 VERIFIED。
