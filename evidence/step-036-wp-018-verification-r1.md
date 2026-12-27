# DS-0048｜STEP-036 WP-018 · R1 整改后独立复验证据

- 执行者：A16 自动化测试智能体·DS
- 复验时间：2026-12-26（UTC+08:00）
- 被验 commit：**`6dbffa59379a057a484c71f3b00b1cc48bb017e8`**
  （`fix(ds-DS-0047): WP-018 R1 整改（受保护字段/schema 绑定/错误分类/租户隔离）`；
  父 `0103c1dc2eb61fd4e2ebdb5ab7aef9e930871201`；14 files +2551/−397）
- 基线：`0103c1dc...`（A16 上轮验证 `87013f28...`，47 例，父 `0103c1dc`）
- 复验分支：`feat/ds-DS-0048-step-036-wp-018-reverify-r1`
  （自 `6dbffa593...` 新建；仅本地，未 push）
- worktree：`workspace/ds/A16-automation-qa/worktrees/DS-0048`
- 分支提交链：
  - `6dbffa59379a057a484c71f3b00b1cc48bb017e8`（被验 A13 R1 HEAD）
  - `459a38b7417bdcc96f5063a7d4bbe4bcb6b92278`（cherry-pick 上轮 `87013f28`：47 例验证测试 + 旧证据）
  - 本轮 R1 复验提交（适配上轮 47 例 + 新增 R1 断言/证据；SHA 见回执）

## 0. 结论先行（FAIL）

**R1 复验结论：FAIL —— R1 整改未全部闭环，仍有阻断性安全残余。**

- 上轮 47 例独立验证测试按 R1 新语义适配（FrozenClock、`register_config_schema(tenant,...)`、
  `PgReleaseService(tenant_id=..., clock=...)`、schema_ref 夹具注册真实 schema）后，
  **47/47 全部通过，断言未削弱**。
- 本轮新增 R1 专项断言 **19 例**（unit 12 + integration 7）：
  **unit 9 passed / 3 failed；integration 7 passed**。
- **3 个真实失败**（保持严格期望，未弱化测试、未改 A13 代码）：
  1. **R1-01 残余（阻断/高）**：受保护语义仍可经“同义词/拆分拼写”进入 schema 字段与
     白名单并被局部覆盖：`access_control`、`access_rules`、`data_region`、`max_rpm`、
     `max_qps`、`max_concurrent`、`concurrency`、`retention_days`、`bud_get`、
     `b_u_d_g_e_t`、`bud9get`、`schema_ref`。R1-01 的“正向窄白名单”未落地（仍是关键词
     denylist）；其中 `schema_ref` 是上一轮 `PROTECTED_FIELD_ROOTS` 已列名的受保护根，
     归一化重构后失去保护，属回归。
  2. **R1-07 残余（低）**：ReDoS 注册检查漏掉“顺序重复量词链”：
     `a*a*a*a*a*a*a*a*a*a*b`、`a+a+a+a+a+a+a+a+a+a+b`、`.*.*.*.*.*.*.*.*.*.x`、
     `a{1,1000}a{1,1000}a{1,1000}a{1,1000}b` 均注册成功（经典灾难性回溯；默认
     字符串上限 4096 不能阻止回溯挂起）。
  3. **R1-01 递归残余（低）**：深度 1200 的嵌套 override 触发裸
     `RecursionError`（非 `ReleaseError`/TypedError），`iter_protected_paths` 无深度上限。
- 其余 R1 清单 **PASS**：R1-02、R1-03、R1-04、R1-05、R1-06、R1-08、R1-09 的独立断言
  （含真实 PG）全部通过。

### 六 Case 复验判定（对 `6dbffa5`）

| Case | 轨 | 复验判定 | 依据（摘要） |
|---|---|---|---|
| TC-018-POS | OFFLINE | **PASS** | 上轮 3 例正向全链在 R1 语义下全部通过（config 全链、全类别传递闭包、暂停/回滚/固定链） |
| TC-018-NEG | OFFLINE | **PASS** | 上轮 12 例反例全部通过；另新增 R1 schema_ref 强制绑定与空 agent_key 类型化断言通过 |
| TC-018-INTEGRATION-1 | INTEGRATION | **PASS** | 真实 PG `ds0048_wp018`（0006）+ A16 独占 Redis `127.0.0.1:16408`：上轮 11 例 + R1 7 例全部通过（并发CAS/missing refs/撤销复用/在途固定/权限活检/PG 错误映射/租户隔离等） |
| TC-018-SECURITY-2 | SECURITY | **FAIL** | 受保护语义同义词仍可局部覆盖（R1-01 残余，阻断）；顺序量词 ReDoS（R1-07）与深嵌套 RecursionError 亦未闭环 |
| M04-FUNC | CONTRACT | **PASS** | 上轮 7 例合同断言在 R1 语义下全部通过（状态机/原子绑定/全类别闭包/灰度影响分析/合法回滚/TypedError/实时停用） |
| M04-EDGE | SECURITY | **FAIL** | M04-R02“权限/版本/数据分级/预算/审计/外部 API 规则不得通过局部配置覆盖”仍有残余：`access_control`/`max_rpm`/`data_region` 等可进白名单并被覆盖 |

> 六 Case 中 4 个 PASS、2 个 FAIL（TC-018-SECURITY-2、M04-EDGE）；**整体复验 FAIL**，
> 交 A01 裁定是否进入 R2。A16 不自行修复、不改 A13 代码。

## 1. R1 清单逐条复验结论

| R1 项 | 结论 | 独立断言/证据（本轮新增或上轮适配） |
|---|---|---|
| R1-01 受保护字段归一化+递归+嵌套 object | **FAIL（部分）** | PASS 部分：`test_tc018_security_2_r1_protected_field_name_variants_denied`（suffix/camelCase/全角/零宽/分隔符/CJK 20 个变体注册即 ACL_DENIED）、`test_tc018_security_2_r1_nested_object_and_list_protected_keys_denied`（嵌套 dict/list、良性嵌套对象、深度 1–3 全部 ACL_DENIED）。FAIL 部分：`test_tc018_security_2_r1_protected_semantics_still_reachable_through_synonyms`（12 个语义/拆分同义词仍可注册白名单并覆盖）、`test_tc018_security_2_r1_deep_nested_override_is_typed_error`（1200 层裸 RecursionError） |
| R1-02 schema_ref 强制绑定 | **PASS** | `test_tc018_neg_r1_schema_ref_forces_registered_schema_and_digest_binding`：不传 schema 也按 schema_ref 强制校验；config 违反→MODEL_SCHEMA_INVALID；未注册→MODEL_SCHEMA_INVALID；入参 schema 不一致/同引用不同内容→MODEL_SCHEMA_INVALID；合法→VALIDATED 且绑定 schema_digest；required_schema 只匹配带真实 schema_digest 的目标（白盒伪造“已发布但未验证 schema”被 VERSION_CONFLICT 拒）。PG：`test_tc018_integration_1_r1_pg_schema_digest_bound_persisted_and_tamper_refused`（schema_digest 落库、新实例解析通过、DB 篡改后 VERSION_CONFLICT、未注册 schema_ref 后仍 DRAFT） |
| R1-03 PG I/O/DataError 类型化 | **PASS** | `test_tc018_integration_1_r1_pg_operational_error_maps_to_retryable_typed`：真实不存在的 PG 库→`OperationalError` 映射为 `ReleaseError(DEPENDENCY_UNAVAILABLE, retryable=True, correlation_id 透传, __cause__=OperationalError)`（读+写）；`test_tc018_integration_1_r1_pg_data_error_maps_to_typed_release_error`：引擎边界注入 SQLAlchemy `DataError`→`ReleaseError(MODEL_SCHEMA_INVALID, retryable=False, __cause__=DataError)` |
| R1-04 config_schema 租户隔离 | **PASS** | 内存：`test_tc018_security_2_r1_config_schema_tenant_isolated`（A 注册 schema 对 B 不可见；B 可注册同名同版本不同定义；各 revision 仅按本租户定义校验；第三租户不可用）。PG：`test_tc018_integration_1_r1_pg_config_schema_tenant_isolated_and_columns`（`config_schema.tenant_id` NOT NULL、唯一索引 `ux_config_schema_tenant_version` 含 tenant_id、`release_manifest.schema_digest` 列、两租户同名同版本不同 digest 两行、A 对 B 不可见） |
| R1-05 ID-only 跨租户 | **PASS** | PG：`test_tc018_integration_1_r1_pg_id_only_requires_tenant_scope`（未绑定：get/validate/publish/suspend/revoke/get_rollout/complete/cancel/get_config_revision 全部 ACL_DENIED；绑定他租户：ID-only 访问→VERSION_CONFLICT；显式 tenant 不符→ACL_DENIED；所有者清单/灰度/绑定/配置状态不变）。内存：`test_tc018_security_2_r1_memory_id_only_tenant_scope_denies_cross_tenant`（get/validate/revoke/suspend/get_config_revision/get_rollout 携带他人 tenant → VERSION_CONFLICT，状态不变） |
| R1-06 now 不可绕过 | **PASS** | 内存：`test_tc018_security_2_r1_default_clock_rejects_external_now_bypass`（SystemClock 下 approve/publish 传 VERIFY_NOW→MODEL_SCHEMA_INVALID、状态不变；无 now 正常路径成功；过期审批仍 APPROVAL_REQUIRED）。PG：`test_tc018_integration_1_r1_pg_default_clock_rejects_now_override`（同上跨真实 PG 实例） |
| R1-07 ReDoS pattern 拒 + 长度上限 | **FAIL（部分）** | PASS 部分：`test_tc018_security_2_r1_redos_and_oversized_values_rejected`（`(a+)+$`/`(a|aa)+$`/`([a-z]+)*$`/`(a+){2,}$`/`a{5000}`/300 字符 pattern 注册即 MODEL_SCHEMA_INVALID；4097 字符串、257 数组、max_length/max_items 超限全部 MODEL_SCHEMA_INVALID）。FAIL 部分：`test_tc018_security_2_r1_redos_linear_quantifier_chain_residual`（顺序重复量词链 4 种全部注册成功） |
| R1-08 report_baseline_result probe DomainError → AUTO_STOPPED | **PASS** | `test_tc018_security_2_r1_baseline_failure_autostops_on_probe_domain_error`：探针抛 DomainError(ACL_DENIED) 与 RuntimeError 两路，`report_baseline_result(False)` 均返回 AUTO_STOPPED、`rollback_blocked_reason` 非空且含诊断、`get_rollout` 落库一致；探针恢复后 Agent 仍绑定旧版本（不恢复失效权限） |
| R1-09 opt_in_agent 空 agent_key | **PASS** | 内存：`test_tc018_neg_r1_opt_in_agent_invalid_agent_key_is_typed_release_error`（""/"   "/129 字符 → ReleaseError MODEL_SCHEMA_INVALID、retryable=False、correlation_id 透传、无 Agent 绑定）；PG：`test_tc018_integration_1_r1_pg_opt_in_agent_empty_key_is_typed_error`（空/空白 → ReleaseError，agent_binding 行数 0） |
| R1-10 观察项 | 说明 | A13 已修项由 A13 自测覆盖；A16 复验发现见第 3 节（含过度拦截观察与 schema_ref 回归） |

## 2. 上轮 47 例的 R1 语义适配（断言未削弱）

| 适配点（R1 新语义） | 改动方式 |
|---|---|
| 可信时钟：默认 SystemClock 拒绝外部 now | in-memory `ReleaseService(clock=FrozenClock(VERIFY_NOW))`；PG `PgReleaseService(..., clock=FrozenClock(NOW))`（原 `now=` 调用与断言原样保留） |
| schema 注册/覆盖 API 显式租户 | `register_config_schema(tenant, schema)`、`validate_local_overrides(tenant, ...)`、`apply_local_overrides(tenant, ...)` |
| schema_ref 非空必须绑定本租户已注册 schema | `a16-prompt@1`、`a16-llm-api@2`、`a16-model-api@2`、`a16-sec-llm@3` 夹具改为注册最小宽松 `ConfigSchema`（`make_open_schema` helper）；契约测试中原先“配置 schema 不得含受保护字段名”的 fixture 改为合规字段 + 受保护名 override 反例 |
| PG 门面 ID-only 必须绑定可信 tenant | 所有 PG 夹具 `PgReleaseService(engine, tenant_id=tenant, clock=FrozenClock(NOW))`；并发另一租户夹具绑定 `tenant_id=other`；`try/finally dispose` 保留 |
| 独占环境 | PG 新建 `ds0048_wp018`（0006 head）；Redis 改 A16 自启独占实例 `127.0.0.1:16408/0`（`--save "" --appendonly no`）；指纹断言与默认 URL 同步更新为 `ds0048_wp018` / db0 |
| 新增字段/限制 | `ConfigRevision.compute_digest` 纳入 schema 绑定后仍断言 `approved_digest==content_digest==compute_digest`；旧断言数值（row_version 1→2→3→4…）未改 |

- 47 例计数保持不变：unit 15、contract 7、security 14、integration 11；**全部 passed**。
- 未删除/跳过/放宽旧断言；唯一“改 fixture”是 R1 新语义明确不接受旧写法之处（受保护字段名
  不得再出现在 schema.fields；schema_ref 必须注册真实 schema；时钟/租户为构造参数）。

## 3. 发现（缺陷 / 残余，交 A01 裁定）

### D-R1-A16-01（阻断/高，R1-01 残余）：受保护语义同义词/拆分拼写仍可进白名单并局部覆盖

最小复现（`6dbffa5`，纯内存）：

```python
from industrial_ai.platform.releases import ConfigFieldSpec, ConfigSchema, ReleaseService
from industrial_ai.contracts.clock import FrozenClock
from datetime import UTC, datetime
from uuid import uuid4

svc = ReleaseService(clock=FrozenClock(datetime(2027, 1, 15, 9, 30, tzinfo=UTC)))
t = uuid4()
name = "access_control"  # 也可替换为 max_rpm / data_region / bud_get / schema_ref ...
svc.register_config_schema(
    t,
    ConfigSchema(
        schema_id="x",
        version="1",
        fields={name: ConfigFieldSpec(type="string")},
        overridable_fields=(name,),
    ),
)  # -> 成功（期望 ACL_DENIED）
svc.validate_local_overrides(
    t, "x", "1", {name: "override"}
)  # -> 返回 {'access_control': 'override'}
```

本轮实测被接受并可覆盖的 12 个名（同一最小复现逐一）：`access_control`、`access_rules`、
`data_region`、`max_rpm`、`max_qps`、`max_concurrent`、`concurrency`、`retention_days`、
`bud_get`、`b_u_d_g_e_t`、`bud9get`、`schema_ref`。

- 影响：M04-R02 明确“权限、版本、数据分级、预算、审计、外部 API 规则不得通过局部配置覆盖”；
  `access_control`（权限）、`max_rpm`/`max_qps`/`max_concurrent`（限流/配额）、
  `data_region`（数据区域/外发规则）、`schema_ref`（上一轮已列入 PROTECTED_FIELD_ROOTS，
  本轮归一化后遗漏）均仍可被 schema 作者白名单化并由 Agent 局部覆盖。
- 根因方向（供 A13）：R1-01 仍为关键词 denylist + 归一化；`normalize_field_name` 仅拆
  camelCase/分隔符，`bud_get`/`b_u_d_g_e_t`/`bud9get` 不会还原成 `budget`；同义词
  `access_control`/`max_rpm` 不在 PROTECTED_KEYWORDS；`is_protected_field` 只按 token 匹配，
  多 token 旧根 `schema_ref` 丢失。
- 建议：落实 A01 要求的“正向窄白名单”（schema 可白名单的字段名/语义仅允许显式安全集），
  或至少补齐同义词/模糊归一化 + 旧 PROTECTED_FIELD_ROOTS 全量回归。

### D-R1-A16-02（低，R1-07 残余）：顺序重复量词链 ReDoS pattern 注册成功

最小复现：

```python
schema = ConfigSchema(
    schema_id="x",
    version="1",
    fields={"text": ConfigFieldSpec(type="string", pattern="a*a*a*a*a*a*a*a*a*a*b")},
)
svc.register_config_schema(t, schema)  # -> 成功（期望 MODEL_SCHEMA_INVALID）
```

本轮实测被接受的 4 个 pattern：
`a*a*a*a*a*a*a*a*a*a*b`、`a+a+a+a+a+a+a+a+a+a+b`、`.*.*.*.*.*.*.*.*.*.x`、
`a{1,1000}a{1,1000}a{1,1000}a{1,1000}b`。
现有 `_pattern_has_dangerous_quantifier` 只查“相邻量词/组后量词/超大 {m,n}”，未识别
“多段量词顺序重叠”的灾难性回溯；即使配置字符串有 4096 上限，短输入即可指数回溯
（A17 探针 30 字符约 3.3s；A16 未在测试中喂入超长输入以免挂起）。R1-07 未闭环。

### D-R1-A16-03（低，R1-01 递归残余）：1200 层嵌套 override 抛裸 RecursionError

最小复现：schema `{"settings": {"type":"object"}}` 白名单 `settings`；构造 1200 层
`{"settings": {"settings": ... {"leaf": "x"}}}` 后调用
`validate_local_overrides(t, schema_id, "1", payload)` → `RecursionError: maximum recursion
depth exceeded`（非 `ReleaseError`/TypedError）。同输入 600–900 层可正常返回 ACL_DENIED；
1200 层栈溢出。影响：`iter_protected_paths` 无深度/节点数上限，失败语义违反 M04-R02
“统一 TypedError”。

### 观察（非阻断，不改变本轮判定）

- **O-R1-01 过度拦截误杀**：R1-01 关键词匹配过宽，常见合法配置字段被 schema 注册直接
  `ACL_DENIED`：`max_tokens`、`log_level`、`author`、`tokenizer`、`server`、`driver`、
  `system_prompt`、`feature_gate`、`index_generation`、`whatever` 等（因 `token`/`level`/
  `auth`/`ver`/`system`/`gate`/`generation` 子串）。建议与 D-R1-A16-01 一并按“正向窄
  白名单”重设计，而非无限扩充 denylist。
- **O-R1-02**：R1-05 的 PG 门面未绑定作用域时 ID-only 全 ACL_DENIED（符合 A18 H-03 的
  期望），但 `save()` 等带 manifest.tenant_id 的入口仍允许未绑定门面写入（设计上取
  对象自身 tenant）；生产装配需调用方显式绑定 scope，已列未验证边界。
- **O-R1-03**：R1-02 后 `schema_ref=None` 的旧清单仍可 validate/publish（兼容既有 14 例），
  其不能匹配依赖的 `required_schema`（已由 `schema_digest is None` 拒绝），非绕过。
- 环境观察：与上轮一致，integration 全量需同时设 `INDUSTRIAL_DATABASE_URL`（`migrations/env.py`
  的 `load_settings()`）；不设时既有 `test_pg_persistence` 迁移用例会落到 sqlite 而失败。
  unit/contract/security 三轨严格不设 `INDUSTRIAL_*`。

## 4. 全量门禁结果（`6dbffa5` + 本轮验证文件）

环境：Windows；Python 3.14.5；uv 0.11.20；PostgreSQL 16.14；Redis 5.0.14.1。
隔离：PG **新建独占库 `ds0048_wp018`**（`alembic current = 0006 (head)`）；
Redis **A16 自启独占实例 `127.0.0.1:16408`**（`--save "" --appendonly no`；未 FLUSH 共享
Redis、未用他人 db；结束后 `redis-cli -p 16408 shutdown nosave`）。
integration 环境变量：
`INDUSTRIAL_TEST_PG_URL=postgresql+psycopg://postgres@localhost:5432/ds0048_wp018`、
`INDUSTRIAL_TEST_REDIS_URL=redis://localhost:16408/0`、
`INDUSTRIAL_DATABASE_URL=postgresql+psycopg://postgres@localhost:5432/ds0048_wp018`；
unit/contract/security 不设任何 `INDUSTRIAL_*`。

| # | 命令 | passed | failed | skipped | exit |
|---|---|---:|---:|---:|---:|
| 1 | `uv run pytest tests/unit -q` | 599 | **3** | 0 | **1** |
| 2 | `uv run pytest tests/contract -q` | 82 | 0 | 0 | 0 |
| 3 | `uv run pytest tests/security -q` | 104 | 0 | 0 | 0 |
| 4 | `uv run pytest tests/integration -q -m integration`（隔离 PG + 独占 Redis） | 128 | 0 | 0 | 0 |
| 5 | `uv run ruff check src tests tools migrations` | — | — | — | 0（All checks passed!） |
| 6 | `uv run mypy` | — | — | — | 0（Success: no issues found in 54 source files） |
| 7 | `uv run python tools/check_comments.py` | — | — | — | 0（PASS） |
| 8 | `uv run python tools/check_architecture.py` | — | — | — | 0（PASS） |
| 9 | `uv run python tools/check_secrets.py` | — | — | — | 0（PASS） |
| 10 | `uv run python tools/validate_starter.py --self-test` | — | — | — | 0（Negative fixture checks: 4；Static package PASS） |
| 11 | `git diff --check` | — | — | — | 0 |
| 12 | `git diff --cached --name-only -- specs execution PACKAGE_MANIFEST.sha256 pyproject.toml uv.lock tests/conftest.py migrations` | — | — | — | 0 且输出为空 |

- 四轨总数：unit **602**（599 passed + 3 failed）、contract **82**、security **104**、
  integration **128**。
- 相对 A13 R1 自测计数增量：unit 575 → 602（+15 适配上轮 + 12 R1 新增，其中 3 个为
  本轮 FAIL 发现）、contract 75 → 82（+7）、security 90 → 104（+14）、
  integration 110 → 128（+11 适配上轮 + 7 R1 新增）。
- 门禁唯一失败 = 3 个 R1 残余缺陷测试（`tests/unit/test_wp018_verify_r1.py`）；其余全部通过。
- 原始日志：`workspace/ds/A16-automation-qa/deliverables/DS-0048/logs/01-unit.log` …
  （同目录含 `11-git-diff-check.log`、`12-frozen-diff.log`、`13-commit.log`）。
- 上述 3 个失败为**真实失败**（保持严格断言、未弱化测试、未修改 A13 实现），
  交 A01 裁定 R2；静态门禁全部通过不改变“功能/安全复验 FAIL”的结论。

## 5. 本轮改动文件（相对 `6dbffa5`）

- cherry-pick 自上轮 `87013f28` 并在此轮适配：`tests/unit/test_wp018_verify_core.py`、
  `tests/unit/_wp018_verify_support.py`、`tests/contract/test_wp018_verify_contract.py`、
  `tests/security/test_wp018_verify_security.py`、
  `tests/integration/test_wp018_verify_integration.py`、`evidence/step-036-wp-018-verification.md`
  （旧证据保留不动，仅作为上轮历史）。
- 本轮新增：`tests/unit/test_wp018_verify_r1.py`（12 例，9 pass / 3 fail）、
  `tests/integration/test_wp018_verify_r1_integration.py`（7 例）、
  `evidence/step-036-wp-018-verification-r1.md`（本证据）。
- **未改** A13 的实现代码/迁移/测试、`specs/**`、`execution/**`、PACKAGE_MANIFEST.sha256、
  pyproject/uv.lock/tests/conftest.py、tools/**；未 push。
- `git diff --cached --name-only -- specs execution PACKAGE_MANIFEST.sha256 ... migrations` 为空。

## 6. 未验证边界 / 不宣称

- 本证据是 A16 独立复验，**不替代** A17 代码审查、A18 安全审计、A15 功能测试、A04 验收；
  最终状态/LEDGER/HANDOFF 由 A01/A04 回填（未写 `execution/**`）。
- 未调用真实模型/外部付费 API/真实客户数据；全部 fixture 为 A16 虚构。
- 并发仅两线程/两连接关键 CAS（上轮 11 例 integration 已适配复跑）；未做高并发/长事务/
  死锁/性能压测。
- 未做生产迁移窗口/备份恢复；Redis 仅验证派生信号与 PG 权威（上轮 integration 适配后
  通过），未做多实例 pub/sub 消费端压测。
- DataError 映射用引擎边界注入的 SQLAlchemy `DataError` 验证（真实 PG 合法路径不会
  产生 DataError：边界校验先行）；真实 OperationalError 用不存在库名的连接失败验证。
- 未复验 R1-10 中 A13 自报已修/不修的每一项（如 M01 audit_event、M09 runtime 接入、
  依赖逐个活检等），仅覆盖 A01 R1-01..09 清单与上轮 Case 回归。
- 未验证 HTTP/OpenAPI 路由层（本包未提供）。

## 7. 复现命令（本 worktree）

```powershell
# offline / contract / security（不设置任何 INDUSTRIAL_* 环境变量）
uv run pytest tests/unit -q            # 3 failed（预期，见 D-R1-A16-01/02/03）
uv run pytest tests/contract -q
uv run pytest tests/security -q

# integration（独占 ds0048_wp018 + A16 独占 Redis 16408/0）
$env:INDUSTRIAL_TEST_PG_URL='postgresql+psycopg://postgres@localhost:5432/ds0048_wp018'
$env:INDUSTRIAL_TEST_REDIS_URL='redis://localhost:16408/0'
$env:INDUSTRIAL_DATABASE_URL='postgresql+psycopg://postgres@localhost:5432/ds0048_wp018'
uv run pytest tests/integration -q -m integration

uv run ruff check src tests tools migrations
uv run mypy
uv run python tools/check_comments.py
uv run python tools/check_architecture.py
uv run python tools/check_secrets.py
uv run python tools/validate_starter.py --self-test
git diff --check
```

本 R1 复验提交：`feat/ds-DS-0048-step-036-wp-018-reverify-r1` 分支最终提交（仅本地，
未 push；SHA 见回执 `DS-0048-A16-reverify-receipt.md`）。
