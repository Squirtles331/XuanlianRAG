# DS-0058｜STEP-036 WP-018 · R3 整改后终验证据（安全正则子集）

- 执行者：A16 自动化测试智能体·DS
- 复验时间：2026-12-26（UTC+08:00）
- 被验 commit：**`b0520e6a7f1d693269694784feef49e635fc818a`**
  （`fix(ds-DS-0057): WP-018 R3 整改（安全正则子集，闭合 ReDoS）`；父
  `6161b7204a8e5157679816ab07c826f0c955da5e`；4 files +630/−143：
  `config_schema.py`、`tests/unit/test_wp018_r3_remediation.py`、
  `tests/security/test_wp018_r3_security.py`、`evidence/step-035-wp-018-remediation-r3.md`）
- 基线链：`0103c1dc`（实施）→ `6dbffa5`（R1）→ `6161b72`（R2）→ **`b0520e6`（R3）**
- 复验分支：`feat/ds-DS-0058-step-036-wp-018-verify-r3`（自 `b0520e6` 新建；
  仅本地，未 push）
- worktree：`workspace/ds/A16-automation-qa/worktrees/DS-0058`
- 提交链：`b0520e6` → `3b305ac`（cherry-pick DS-0043 47 例）→ `263cf0e`（cherry-pick
  DS-0048 R1 19 例）→ `9404d00`（cherry-pick DS-0053 R2 适配）→ 本轮 R3 终验提交（SHA 见回执）
- 历史证据保留：`evidence/step-036-wp-018-verification.md`（DS-0043）、
  `evidence/step-036-wp-018-verification-r1.md`（DS-0048，6dbffa5 上 FAIL）、
  `evidence/step-036-wp-018-verification-r2.md`（DS-0053，6161b72 上 PASS）；本证据为 b0520e6 R3 终验。

## 0. 结论先行（PASS）

**R3 终验结论：PASS（工程终验通过；六 Case 全部 PASS；无阻断残留，无 FAIL/SKIPPED）。**

- **A17 `?` 三例 + A18 两例 + 旧 R1/R2 恶性例全部注册拒绝**：
  - A17：`a?`×30+`b`、`(a?)`×30+`b`、`(?:a?){30}a{30}b` → 全部
    `MODEL_SCHEMA_INVALID`。
  - A18：`[a]*[a-a]*[aa]*[a\x61]*b`、`(a|aa)`×30+`b` → 全部 `MODEL_SCHEMA_INVALID`。
  - 旧 R1/R2：`(a+)+$`、`(a|aa)+$`、`([a-z]+)*$`、顺序重复量词链
    `a*a*…b`/`a+a+…b`/`.*.*…x`/`a{1,1000}…b`、`[a-z]*…x`、`\d+\d+\d+x`、`\d+\d+`、
    `a+a+a`、`a{2}a{2}`、`[a-z]+[a-z0-9]+`、`a?b` 等 19 个恶意样例均拒绝；
    未注册 `ConfigFieldSpec` 的直接 `check_value_issues` 同样返回 issue（不进入 `re`）；
    注册计时单次 <1s、合计 <2s。
- **合法正例可注册并正确匹配**：`\d+\.\d+`、`\d{4}-\d{2}-\d{2}`、`\w+@\w+\.\w+`、
  `[a-z]+\s+[a-z]+`、`[a-z]+_[a-z]+` 五个必须正例 + `\d+-\d+`、`[A-Za-z]+ [A-Za-z]+`、
  `^[a-z]+$`、`\d{2,}-\d{2,}`、`[a-z][a-z0-9_-]*` 全部注册成功；合法值经
  `validate_config_revision` 通过、非法值 `MODEL_SCHEMA_INVALID`。
- **子集外构造全部拒绝**：分组/命名组/交替/未转义点/取反类/`\D`/内联标志
  `(?i)`/`(?x)`/可选与懒惰量词 `a??`/`a+?`/`a*?`/反向引用 `\1`/环视 `(?=a)`/`(?!a)`/
  相邻重复量词 `a{2}{3}`/`a**`/中间锚点 `a^b`、`a$b`/`\b` 等 20 例 → 全部
  `MODEL_SCHEMA_INVALID`。
- **R1/R2 已闭环项无回退**：携带的 70 例上轮验证测试（上轮 47 例 + R1 19 例 + R2 4 例）
  在 `b0520e6` 全部通过；全量四轨（含 A13 R3 自测与既有 14 例）全绿。
- 四轨计数：unit **618**、contract **82**、security **109**、integration **128**，
  0 failed / 0 skipped，exit 0；静态门禁全 exit 0；alembic 0006 head up/down/up 可逆。

### 六 Case 最终判定（`b0520e6`）

| Case | 轨 | 最终判定 | 依据（摘要） |
|---|---|---|---|
| TC-018-POS | OFFLINE | **PASS** | 15 例 OFFLINE 全链全部通过（config 全链、全类别传递闭包、暂停/回滚/固定） |
| TC-018-NEG | OFFLINE | **PASS** | 12 例反例 + R1/R2 安全/目录/ReDoS/深嵌套断言全部通过；R3 新增正反 regex 断言通过 |
| TC-018-INTEGRATION-1 | INTEGRATION | **PASS** | 真实 PG `ds0058_wp018`（0006）+ A16 独占 Redis `127.0.0.1:16412`：18 例全部通过 |
| TC-018-SECURITY-2 | SECURITY | **PASS** | 安全正则子集闭环 `?`/字符类别名/交替链/旧恶性例；5+5 合法正例匹配通过；R1/R2 安全断言无回退 |
| M04-FUNC | CONTRACT | **PASS** | 7 例 CONTRACT 断言全部通过 |
| M04-EDGE | SECURITY | **PASS** | 14 例 SECURITY 断言全部通过 |

## 1. R3 复验逐项结果

| R3 项 | 结论 | 独立断言（本轮新增/携带） |
|---|---|---|
| R3-01 / A17 DEFECT-05 + A18 R2-L-01：`?`、字符类别名、交替组、旧 R1/R2 恶性例拒 | **PASS** | `tests/unit/test_wp018_verify_r3.py::test_tc018_security_2_r3_a17_a18_and_r1_r2_regex_attacks_rejected_fast`：19 个恶意样例（含 A17 3 例、A18 2 例、旧 R1/R2 全部）逐一注册 → `ReleaseError(MODEL_SCHEMA_INVALID)`，单次 <1s、合计 <2s；同步 `check_value_issues` 直接守卫测试返回 issue 且 <1s |
| R3-02 / A17 DEFECT-06：合法 pattern 恢复可注册并正确匹配 | **PASS** | `test_tc018_security_2_r3_safe_subset_positive_patterns_register_and_match`：10 个正例逐一注册成功、合法值 VALIDATED、非法值 MODEL_SCHEMA_INVALID（含五个必须正例） |
| R3-03：安全子集严格结构（子集外构造拒） | **PASS** | `test_tc018_security_2_r3_non_subset_constructs_rejected`：20 个结构外构造（分组/交替/点/取反类/`\D`/内联标志/懒惰与可选量词/反向引用/环视/重复量词/中间锚点/`\b`）注册即 MODEL_SCHEMA_INVALID |
| R3-04：R1/R2 已闭环项无回退 | **PASS** | 携带的 70 例上轮 verify 测试全部通过（unit 31 + contract 7 + security 14 + integration 18）；全量四轨含 A13 R3 自测（unit 584 / security 95 基线）全部通过 |
| R3-05：全量四轨 + 静态门禁 + 迁移 | **PASS** | 见第 2 节计数；alembic `0006 (head)` → `downgrade 0005` → `upgrade head` → `0006 (head)` 全部 exit 0 |

### 判定说明（如实）

- 本轮 `b0520e6` 上**没有失败测试**；上一轮 DS-0053 的 3 个原 FAIL 测试在 R2 已转绿，
  本轮继续通过（未回退）。
- 上轮及本轮未发现新的阻断/残留问题。R3 的“安全子集”是有意收窄：分组、交替、
  `?`（可选/懒惰）、`.`、取反类、`\D`、内联 `(?i)`/`(?x)`、反向引用、环视、非 ASCII
  不支持；若后续业务需子集外能力须走评审（A13 R3 证据已记录，A16 同口径复验）。

## 2. 全量门禁结果（`b0520e6` + 本轮验证文件）

环境：Windows；Python 3.14.5；uv 0.11.20；PostgreSQL 16.14；Redis 5.0.14.1。
隔离：PG **新建独占库 `ds0058_wp018`**（`alembic current = 0006 (head)`）；
Redis **A16 自启独占实例 `127.0.0.1:16412/0`**（`--save "" --appendonly no`；
未 FLUSH 共享 Redis；结束后 `redis-cli -p 16412 shutdown nosave`）。
integration 环境变量：
`INDUSTRIAL_TEST_PG_URL=postgresql+psycopg://postgres@localhost:5432/ds0058_wp018`、
`INDUSTRIAL_TEST_REDIS_URL=redis://localhost:16412/0`、
`INDUSTRIAL_DATABASE_URL=postgresql+psycopg://postgres@localhost:5432/ds0058_wp018`；
unit/contract/security 不设任何 `INDUSTRIAL_*`。

| # | 命令 | passed | failed | skipped | exit |
|---|---|---:|---:|---:|---:|
| 1 | `uv run pytest tests/unit -q` | 618 | 0 | 0 | 0 |
| 2 | `uv run pytest tests/contract -q` | 82 | 0 | 0 | 0 |
| 3 | `uv run pytest tests/security -q` | 109 | 0 | 0 | 0 |
| 4 | `uv run pytest tests/integration -q -m integration`（隔离 PG + 独占 Redis） | 128 | 0 | 0 | 0 |
| 5 | `uv run ruff check src tests tools migrations` | — | — | — | 0（All checks passed!） |
| 6 | `uv run mypy` | — | — | — | 0（Success: no issues found in 54 source files） |
| 7 | `uv run python tools/check_comments.py` | — | — | — | 0（PASS） |
| 8 | `uv run python tools/check_architecture.py` | — | — | — | 0（PASS） |
| 9 | `uv run python tools/check_secrets.py` | — | — | — | 0（PASS） |
| 10 | `uv run python tools/validate_starter.py --self-test` | — | — | — | 0（Negative fixture checks: 4；Static package PASS） |
| 11 | `git diff --check` | — | — | — | 0 |
| 12 | `git diff --cached --name-only -- specs execution PACKAGE_MANIFEST.sha256 pyproject.toml uv.lock tests/conftest.py migrations` | — | — | — | 0 且输出为空 |
| 13 | `uv run alembic heads` | — | — | — | 0（`0006 (head)`） |
| 14 | `uv run alembic current` | — | — | — | 0（`0006 (head)`） |
| 15 | `uv run alembic downgrade 0005` | — | — | — | 0（成功） |
| 16 | `uv run alembic upgrade head` | — | — | — | 0（成功） |
| 17 | `uv run alembic current`（升级后） | — | — | — | 0（`0006 (head)`） |

- 与 A13 R3 自测基线（unit 584 / contract 75 / security 95 / integration 110）相比，
  增量全部为 A16 verify 测试：unit +34（15 + 12 + 4 + 3 R3）、contract +7、security +14、
  integration +18；本轮验证测试总数 **73 例**（携带 70 + R3 新增 3）。
- 原始日志：`workspace/ds/A16-automation-qa/deliverables/DS-0058/logs/01-unit.log` …
  `15-migration.log`（含 5 条 alembic 输出；另有 `12-frozen-diff.log`、`13-commit.log`）。
- 迁移输出：`0006 (head)` → downgrade `0006 -> 0005` → upgrade `0005 -> 0006` →
  `0006 (head)`。

## 3. 本轮改动（相对 `b0520e6`）

- 携带并适配 DS-0053（45b3ab9）全部验证测试：上轮 47 例 + R1 19 例 + R2 4 例（共 70 例）
  通过 cherry-pick 3 个提交带入；本轮将环境字面量改为 DS-0058（PG `ds0058_wp018`、
  Redis 16412）与标题同步，未改断言。
- 新增 `tests/unit/test_wp018_verify_r3.py`（3 例）：
  - `test_tc018_security_2_r3_a17_a18_and_r1_r2_regex_attacks_rejected_fast`
  - `test_tc018_security_2_r3_safe_subset_positive_patterns_register_and_match`
  - `test_tc018_security_2_r3_non_subset_constructs_rejected`
- 新增本证据 `evidence/step-036-wp-018-verification-r3.md`。
- **未改** A13 R3 的 `config_schema.py`、R3 新增测试/证据、旧 R1/R2 实现、迁移、契约；
  **未改** `specs/**`、`execution/**`、`PACKAGE_MANIFEST.sha256`、`pyproject.toml`、
  `uv.lock`、`tests/conftest.py`、tools/**。
- `git diff --cached --name-only -- specs execution PACKAGE_MANIFEST.sha256 ... migrations`
  为空；提交后 worktree clean。

## 4. 残留 / 观察

- **无阻断、无 FAIL、无 SKIPPED；无残留缺陷。**
- 设计性边界（非缺陷）：
  - 安全正则子集为有意的功能收窄（不支持分组、交替、`?` 可选/懒惰量词、未转义 `.`、
    取反字符类、`\D/\W/\S`、内联标志 `(?i)`/`(?x)`、反向引用、环视、非 ASCII 等）；
  - 仍使用 Python `re.fullmatch`（未引入 RE2/超时隔离），安全性来自确定性单字符原子
    +量词子集的结构性约束（相邻量词字符集不交/固定原子分隔）与注册+值校验双门禁；
    线性性为结构化论证，未做形式化验证；
  - 嵌套深度上限 16；可覆盖字段正向目录为平台常量；R1 列明不修观察项（旧 digest 不回填、
    FOR UPDATE 性能、audit_event 未写、依赖逐个活检等）保持原说明；
  - `(?i)` 等子集外能力如业务后续需要须走评审（A13 R3 证据记录，A16 按同口径复验）。

## 5. 未验证边界 / 不宣称

- 本证据是 A16 独立工程终验，不替代 A17 代码审查、A18 安全审计、A15 功能测试、A04 验收；
  不写 LEDGER/HANDOFF，不改 specs/execution/PACKAGE_MANIFEST。
- 未调用真实模型/外部付费 API/真实客户数据；全部 fixture 为 A16 虚构。
- 并发仅两线程/两连接关键 CAS（携带的 18 例 integration verify 已在新隔离环境重跑）；
  未做高并发/长事务/死锁/性能压测。
- 未做生产迁移窗口/备份恢复；Redis 只验证 PG 权威 + 派生撤销信号，未做 pub/sub 消费端。
- DataError 映射用引擎边界注入 SQLAlchemy DataError 验证；真实 OperationalError 用
  不存在库名连接失败验证（均来自携带的 DS-0053 verify 测试）。
- ReDoS 计时只断言注册/值校验阶段耗时有界，不对 Python `re` 做超时隔离/形式化证明；
  未对安全子集之外的所有可能正则语义形式做穷举证明。
- 未复验 R1 证据中列明“不修”的观察项（本轮 R3 清单未涉及）。

本 R3 终验提交：`feat/ds-DS-0058-step-036-wp-018-verify-r3` 分支最终提交（仅本地，
未 push；SHA 见回执 `DS-0058-A16-reverify-receipt.md`）。
