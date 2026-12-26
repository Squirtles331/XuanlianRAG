# DS-0053｜STEP-036 WP-018 · R2 整改后独立复验证据

- 执行者：A16 自动化测试智能体·DS
- 复验时间：2026-12-26（UTC+08:00）
- 被验 commit：**`6161b7204a8e5157679816ab07c826f0c955da5e`**
  （`fix(ds-DS-0052): WP-018 R2 整改（正向白名单/ReDoS/深嵌套）`；父
  `6dbffa59379a057a484c71f3b00b1cc48bb017e8`；4 files +799/−28：
  `config_schema.py`、`tests/unit/test_wp018_r2_remediation.py`、
  `tests/security/test_wp018_r2_security.py`、`evidence/step-035-wp-018-remediation-r2.md`）
- 基线链：`0103c1dc`（A13 实施）→ `6dbffa5`（R1）→ **`6161b72`（R2）**
- 复验分支：`feat/ds-DS-0053-step-036-wp-018-reverify-r2`（自 `6161b72` 新建；
  仅本地，未 push）
- worktree：`workspace/ds/A16-automation-qa/worktrees/DS-0053`
- 提交链：`6161b72` → `fd43e5b`（cherry-pick 上轮 `459a38b`/DS-0043 47 例）→
  `641351d`（cherry-pick 上轮 `49f4bf8`/R1 复验 19 例）→ 本轮 R2 复验提交（SHA 见回执）
- 上轮证据保留：`evidence/step-036-wp-018-verification-r1.md`（6dbffa5 上 FAIL 的历史，
  未改动结论）；本证据为 6161b72 的 R2 复验结论。

## 0. 结论先行（PASS）

**R2 复验结论：PASS（工程复验通过，六 Case 全部 PASS；无阻断残留）。**

- 上轮 3 个 FAIL 残余全部转绿（测试改名为 R2 复核并加强断言，未削弱）：
  1. **R2-01 PASS**：12 个同义/拆分名 + `schema_ref` 全部 ACL_DENIED（正向可覆盖目录
     主控 + 语义黑名单纵深）；`system_prompt`/`max_tokens`/`log_level`/`author`/`generate`
     等 12 个普通字段可注册为不可覆盖配置（误杀消除）；正常目录内 override 通过，
     目录外名字注册白名单被拒。
  2. **R2-02 PASS**：顺序重复量词链 7 个 pattern 注册即 `MODEL_SCHEMA_INVALID`，
     计时单次 <1s、合计 <2s；4 个合法简单 pattern 仍可注册。
  3. **R2-03 PASS**：1200 层嵌套 override → `ReleaseError(ACL_DENIED, retryable=False,
     correlation_id)`；1200 层 base config → `ReleaseError(MODEL_SCHEMA_INVALID,
     retryable=False, correlation_id)`；均非 `RecursionError`。
- **R2-04 PASS（无回退）**：携带的 66 例上轮验证测试 + 本轮新增 4 例 R2 断言全部通过；
  R1 已闭环项（schema_ref 绑定、PG 错误映射、租户隔离、ID-only scope、now 拒绝、
  report_baseline_result、opt_in_agent 等）无回退；A13 R2 自测 9 例在全量门禁中通过。
- 四轨全绿（0 failed / 0 skipped）：unit **612**、contract **82**、security **107**、
  integration **128**；ruff、mypy(54)、check_comments、check_architecture、check_secrets、
  validate_starter --self-test、`git diff --check` 全部 exit 0；冻结路径 diff 为空。

### 六 Case 最终判定（`6161b72`）

| Case | 轨 | 最终判定 | 依据（摘要） |
|---|---|---|---|
| TC-018-POS | OFFLINE | **PASS** | 15 例 OFFLINE 验证测试全部通过（config 全链、全类别传递闭包、暂停/回滚/固定链） |
| TC-018-NEG | OFFLINE | **PASS** | 12 例反例 + R1 schema_ref/agent_key 断言 + R2 正向目录/ReDoS/深嵌套断言全部通过 |
| TC-018-INTEGRATION-1 | INTEGRATION | **PASS** | 真实 PG `ds0053_wp018`（0006）+ A16 独占 Redis `127.0.0.1:16410`：上轮 11 例 + R1 7 例全部通过 |
| TC-018-SECURITY-2 | SECURITY | **PASS** | 受保护字段同义/拆分名已被正向目录封堵，合法字段误杀消除；ReDoS/深嵌套 TypedError 已闭环；R1 安全断言无回退 |
| M04-FUNC | CONTRACT | **PASS** | 7 例 CONTRACT 断言全部通过（状态机/原子绑定/全类别闭包/灰度影响分析/合法回滚/TypedError/实时停用） |
| M04-EDGE | SECURITY | **PASS** | 14 例 SECURITY 断言全部通过（缺失/循环/不兼容/撤销依赖、过期审批、在途不漂移、共享升级不影响未订阅、受保护字段不可局部覆盖） |

> 相比 6dbffa5 的 R1 复验（TC-018-SECURITY-2、M04-EDGE FAIL），本轮 3 项残余关闭；
> 六 Case 全部 PASS，R1 已闭环项无回退。本 PASS 为 A16 工程独立复验结论，不替代 A17/A18/A04。

## 1. R2 清单逐条复验

| R2 项 | 结论 | 独立断言（本轮新增/转绿/计时） |
|---|---|---|
| R2-01 正向可覆盖白名单（同义名拒、合法字段可注册不可覆盖、正常 override 通过） | **PASS** | `tests/unit/test_wp018_verify_r1.py::test_tc018_security_2_r2_protected_semantics_synonyms_denied_by_positive_catalog`：12 名（access_control/access_rules/data_region/max_rpm/max_qps/max_concurrent/concurrency/retention_days/bud_get/b_u_d_g_e_t/bud9get/schema_ref）注册即 ACL_DENIED（精确断言 code）；`tests/unit/test_wp018_verify_r2.py::test_tc018_security_2_r2_legit_fields_register_but_cannot_be_overridden`：12 个普通字段注册+完整配置校验通过，但入白名单/局部覆盖均 ACL_DENIED；`...::test_tc018_security_2_r2_positive_catalog_allows_normal_overrides_only`：display_name/max_steps/mode/temperature/top_k/safe_setting 正向 override/apply 通过且不改基线，目录外 wibble 注册白名单被拒、已声明也不可覆盖；另 20 变体归一化/嵌套 dict-list 例仍通过 |
| R2-02 顺序重复量词 ReDoS 注册即拒 + 计时 | **PASS** | `tests/unit/test_wp018_verify_r2.py::test_tc018_security_2_r2_sequential_quantifier_redos_rejected_fast`：7 个灾难性回溯 pattern 逐一 `time.perf_counter` 计时注册，均 MODEL_SCHEMA_INVALID，单次 <1s、合计 <2s；4 个合法简单 pattern 注册成功。转绿：`tests/unit/test_wp018_verify_r1.py::test_tc018_security_2_r2_redos_linear_quantifier_chain_rejected`（4 个原 FAIL pattern 现在全部被拒） |
| R2-03 1200 层嵌套 → ReleaseError（非 RecursionError） | **PASS** | 转绿：`tests/unit/test_wp018_verify_r1.py::test_tc018_security_2_r2_deep_nested_override_is_typed_error`：1200 层 override → ReleaseError ACL_DENIED、retryable=False、correlation_id=a16-r2-deep；新增 `tests/unit/test_wp018_verify_r2.py::test_tc018_security_2_r2_deep_nested_config_is_typed_error`：1200 层 base config → ReleaseError MODEL_SCHEMA_INVALID、retryable=False、correlation_id 透传、revision 仍 DRAFT |
| R2-04 R1 已闭环项不回退 | **PASS** | 携带的 66 例上轮验证测试（47 例 + 19 例）全量重跑全部通过；R1 专项（schema_ref 绑定/tenant 隔离/ID-only scope/now/异常类型/AUTO_STOPPED/空 agent_key）无回退；A13 R2 自测 unit 6 + security 3 在四轨全量中通过；全量计数见第 3 节 |

### R2-01 额外核对（正向目录边界）

- 合法目录见 `PLATFORM_OVERRIDABLE_FIELD_CATALOG` / `PLATFORM_OVERRIDABLE_TOKEN_CATALOG`；
  A16 独立核对：`temperature`/`top_k`/`display_name`/`max_steps`/`mode`/`safe_setting` 等
  正常 override 通过；`wibble`/`foo` 等目录外名即使声明为字段也不可覆盖。
- 语义黑名单纵深仍在：20 个 camelCase/全角/零宽/分隔符/CJK 变体与嵌套 dict/list 保护例
  通过（`test_tc018_security_2_r1_protected_field_name_variants_denied`、
  `test_tc018_security_2_r1_nested_object_and_list_protected_keys_denied`）。
- schema 顶层字段声明不再套用语义黑名单（R2 变更），故 `system_prompt` 等可作不可覆盖
  基础配置；它们进入 `overridable_fields` 或 override 仍 ACL_DENIED。

## 2. 上轮验证测试的 R2 适配（未削弱断言）

- 3 个原 FAIL 测试改为 R2 复核语义并**加强**断言（原只要求注册成功/失败集合为空，
  现增加精确错误码/retryable/correlation_id 断言），全部转绿：
  - `test_tc018_security_2_r1_protected_semantics_still_reachable_through_synonyms`
    → `test_tc018_security_2_r2_protected_semantics_synonyms_denied_by_positive_catalog`
  - `test_tc018_security_2_r1_redos_linear_quantifier_chain_residual`
    → `test_tc018_security_2_r2_redos_linear_quantifier_chain_rejected`
  - `test_tc018_security_2_r1_deep_nested_override_is_typed_error`
    → `test_tc018_security_2_r2_deep_nested_override_is_typed_error`
- 环境字面量：PG `ds0048_wp018` → `ds0053_wp018`；Redis 独占实例 `16408` → `16410`；
  模块 docstring 标题同步为 DS-0053 R2（仅注释/文字，无断言变化）。
- 其余测试断言未改；上轮 47 例的 R1 语义适配（FrozenClock、schema 显式租户、
  PG tenant_id scope、schema_ref 真实 schema 注册）保留。
- 新增 `tests/unit/test_wp018_verify_r2.py` 4 例（R2-01/02/03 独立断言 + 配置路径深嵌套）。
- 验证测试共 **70 例**：unit 31（core 15 + R1 12 + R2 4）+ contract 7 + security 14 +
  integration 18（旧 11 + R1 7）；四轨全量全部通过。

## 3. 全量门禁结果（`6161b72` + 本轮验证文件）

环境：Windows；Python 3.14.5；uv 0.11.20；PostgreSQL 16.14；Redis 5.0.14.1。
隔离：PG **新建独占库 `ds0053_wp018`**（`alembic current = 0006 (head)`）；
Redis **A16 自启独占实例 `127.0.0.1:16410/0`**（`--save "" --appendonly no`；未 FLUSH
共享 Redis，未用他人 db；结束后 `redis-cli -p 16410 shutdown nosave`）。
integration 环境变量：
`INDUSTRIAL_TEST_PG_URL=postgresql+psycopg://postgres@localhost:5432/ds0053_wp018`、
`INDUSTRIAL_TEST_REDIS_URL=redis://localhost:16410/0`、
`INDUSTRIAL_DATABASE_URL=postgresql+psycopg://postgres@localhost:5432/ds0053_wp018`；
unit/contract/security 不设任何 `INDUSTRIAL_*`。

| # | 命令 | passed | failed | skipped | exit |
|---|---|---:|---:|---:|---:|
| 1 | `uv run pytest tests/unit -q` | 612 | 0 | 0 | 0 |
| 2 | `uv run pytest tests/contract -q` | 82 | 0 | 0 | 0 |
| 3 | `uv run pytest tests/security -q` | 107 | 0 | 0 | 0 |
| 4 | `uv run pytest tests/integration -q -m integration`（隔离 PG + 独占 Redis） | 128 | 0 | 0 | 0 |
| 5 | `uv run ruff check src tests tools migrations` | — | — | — | 0（All checks passed!） |
| 6 | `uv run mypy` | — | — | — | 0（Success: no issues found in 54 source files） |
| 7 | `uv run python tools/check_comments.py` | — | — | — | 0（PASS） |
| 8 | `uv run python tools/check_architecture.py` | — | — | — | 0（PASS） |
| 9 | `uv run python tools/check_secrets.py` | — | — | — | 0（PASS） |
| 10 | `uv run python tools/validate_starter.py --self-test` | — | — | — | 0（Negative fixture checks: 4；Static package PASS） |
| 11 | `git diff --check` | — | — | — | 0 |
| 12 | `git diff --cached --name-only -- specs execution PACKAGE_MANIFEST.sha256 pyproject.toml uv.lock tests/conftest.py migrations` | — | — | — | 0 且输出为空 |

- 四轨相对 A13 R2 自测（unit 581 / contract 75 / security 93 / integration 110）增量：
  unit +31、contract +7、security +14、integration +18（全部为本轮携带/新增的 A16 verify 测试）。
- 原始日志：`workspace/ds/A16-automation-qa/deliverables/DS-0053/logs/01-unit.log` …
  `11-git-diff-check.log`、`12-frozen-diff.log`、`13-commit.log`、`14-status.log`。
- 记录一次过程中的静态门禁修正（未隐藏）：首次 ruff 因上轮改动把两个模块 docstring 首行
  拉长到 >100 字符报 E501；缩短并同步为 DS-0053 R2 标题后重跑 ruff exit 0，随后重跑
  unit/contract/security 仍全绿。

## 4. 残留问题 / 观察

- **无阻断、无 FAIL、无 SKIPPED。**
- 设计性边界（非缺陷，来自 A13 R2 证据与 A16 核对）：
  - 可覆盖字段的正向目录是平台常量（非租户可配置），新增业务可覆盖字段需评审加目录；
  - 正则仍用 Python `re`（未引入 RE2），通过结构化拒绝 + 输入长度/嵌套上限控制，
    未对所有正则语义形式做形式化证明；
  - 嵌套深度上限 16；超过即 ACL_DENIED / MODEL_SCHEMA_INVALID；
  - 原 R1 未修观察项（旧 digest 不回填、读路径 FOR UPDATE 性能、traffic_key 默认、
    CAS opt-in None 兼容、M01 audit_event 未写、依赖逐个活检未做等）保持 A13 证据说明，
    非本轮 R2 范围。
- 上轮 R1 观察的过度拦截误杀（max_tokens 等）已随 R2-01 修复：本轮 12 个合法字段
  注册 + 配置校验通过（`test_tc018_security_2_r2_legit_fields_register_but_cannot_be_overridden`）。

## 5. 未验证边界 / 不宣称

- 本证据是 A16 独立工程复验，不替代 A17 代码审查、A18 安全审计、A15 功能测试、A04 验收；
  不写 LEDGER/HANDOFF，不改 specs/execution/PACKAGE_MANIFEST。
- 未调用真实模型/外部付费 API/真实客户数据；全部 fixture 为 A16 虚构。
- 并发仅两线程/两连接关键 CAS（携带的上轮 integration 11 例 + R1 7 例已在新隔离环境
  重跑通过）；未做高并发/长事务/死锁/性能压测。
- 未做生产迁移窗口/备份恢复；Redis 只验证 PG 权威 + 派生撤销信号，未做 pub/sub 消费端。
- DataError 映射用引擎边界注入 SQLAlchemy DataError 验证（真实合法路径边界校验先行）；
  真实 OperationalError 用不存在库名连接失败验证。
- ReDoS 计时仅断言注册阶段耗时有界，不对 Python `re` 引擎本身做超时隔离/形式化证明。
- 未复验 A13 R2 证据中“不修”观察项的修复（与本轮 R2 清单无关）。

## 6. 本轮改动（相对 `6161b72`）

- 新增：`tests/unit/test_wp018_verify_r2.py`（4 例）、
  `evidence/step-036-wp-018-verification-r2.md`（本证据）。
- 携带并适配（cherry-pick 自上轮 DS-0048 `49f4bf8`）：上轮 47 例 5 个测试/helper 文件 +
  `evidence/step-036-wp-018-verification-r1.md` + `test_wp018_verify_r1.py` 等；本轮
  改写 3 个 R1 残余测试名/断言、环境字面量与标题（见第 2 节）。
- 未改 A13 R2 的 `config_schema.py`、新增测试/证据，未改 specs/execution/迁移/锁/依赖；
  `git diff --cached --name-only -- specs execution PACKAGE_MANIFEST.sha256 ... migrations`
  为空。
- 本 R2 复验提交：`feat/ds-DS-0053-step-036-wp-018-reverify-r2` 分支最终提交（仅本地，
  未 push；SHA 见回执 `DS-0053-A16-reverify-receipt.md`）。
