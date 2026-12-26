# DS-0047｜STEP-035 WP-018 实施 · 第 1 轮整改（R1）证据

- 执行者：A13 Python 开发智能体·DS
- 时间：2026-12-26（UTC+08:00）
- 基线：`0103c1dc2eb61fd4e2ebdb5ab7aef9e930871201`（R1 整改在同一分支追加提交，未 amend/rebase）
- 分支：`feat/ds-DS-0042-step-035-wp-018-impl`
- worktree：`C:\Users\s\Doubao\chats\2026-12-22\new-chat\enterprise-agent-team\workspace\ds\A13-python\worktrees\DS-0042`
- 被整改报告：A17 DS-0044、A18 DS-0045、A15 DS-0046、A16 STEP-036 观察 O-036-01/02/03
- 结论先行：**A01 合并的 R1-01～R1-09 全部整改完成并有正反测试；R1-10 低成本观察项按条处理（见第 5 节）。仅工程自检，不宣称 PASS / 验收。** 新 commit sha 见工作区回执 `deliverables/DS-0042/DS-0042-A13-remediation-r1-receipt.md`。

## 1. R1 问题 → 修复 → 验证 三列总表

| 编号（合并去重） | 问题 | 修复（实现） | 验证（测试/命令） |
|---|---|---|---|
| **R1-01**（A17 DEFECT-01 / A18 H-01 / A15 D-046-02） | 受保护字段可按后缀、camelCase、全角/零宽/空白/`-`变体绕过；白名单 object 内嵌受保护键绕过 | `config_schema.py`：`normalize_field_name`（NFKC→去空白/零宽/控制字符→`-./`→`_`→camelCase 拆词→casefold），`PROTECTED_KEYWORDS` 扩充同义/前后缀语词（budget/quota/cost/price/limit/rate、permission/acl/role/auth/allow、audit、version/ver/revision/release/generation、egress/external/api/endpoint/url、classification/sensitivity/level/grade/secret、security/policy/approval/review/gate/signature、credential/password/token/private、system/platform/admin/internal 等）+ CJK 词；`is_protected_field` 对归一化 token 做等值/前后缀匹配（长词再包含匹配）。schema 字段名仅允许 `^[a-z][a-z0-9_]{0,63}$`；`validate_schema_issues` 拒绝受保护语义名进入 `fields` 或 `overridable_fields`（含变体/嵌套路径）。`iter_protected_paths` 递归 dict/list，override 任一路径段命中→`protected`（ACL_DENIED）。object/array 覆盖不再“任意嵌套”：未在 schema 递归声明的 Mapping/list 覆盖→`not_whitelisted` ACL_DENIED。`validate_config_issues` 也递归拒绝配置中的受保护语义键；`apply_local_overrides` 合并后再整份复核。 | `tests/unit/test_wp018_r1_remediation.py`；`tests/security/test_wp018_release_security.py` 的 `test_local_overrides_cannot_override_platform_rules`、新增 `test_wp018_r1_protected_semantic_names_exhaustive_and_nested_lists`（A18 25 个变体名 + 全角/零宽/空白/`-`/`.` + nested dict/list + 正例 name/steps/settings 仍合法）；schema 注册拒绝变体。 |
| **R1-02**（A17 DEFECT-02 / A15 D-046-01 / A18 M-01 / A16 O-036-01） | `schema_ref` 是自述标签；`validate()` 的 schema 校验可选且不与声明比对；`required_schema` 只比字符串 | `ReleaseManifest` 新增 `schema_digest` 并纳入 `compute_digest()`；`validate` 在 `schema_ref` 非空时解析 `schema_id@version`、从**同租户注册表**强制取 schema（未注册→MODEL_SCHEMA_INVALID）、强制 `validate_config_issues` + `required_capabilities`、把 schema 摘要绑定入 manifest（并随 content_digest 进入审批/固定闭包/依赖 digest）；传入 `schema` 与 schema_ref/注册内容不一致→拒绝；schema_ref=None 保留既有兼容语义。`_assert_schema_binding` 在解析/闭包/发布时校验注册表摘要一致；`_check_dependency_compat` 的 `required_schema` 必须命中带非空 schema_digest 的目标。PG `release_manifest.schema_digest` 列（0006）落库。 | `test_wp018_r1_remediation.py::test_schema_ref_forces_registered_schema_validation_and_digest_binding`、`...unregistered_mismatched_or_lenient_schema_rejected`、`...required_schema_only_matches_actually_validated_schema_digest`；`_build_chain`/集成 fixture 注册真实 tenant schema；旧有 schema/依赖测试断言保留。 |
| **R1-03**（A17 DEFECT-03 / A18 L-02） | PG I/O/超时/DataError 原样逃逸，无 retryable/correlation_id；超列宽 DataError | `PgReleaseService._session` 外层统一捕获并映射（保留 `from exc`、透传 correlation_id）：`IntegrityError→VERSION_CONFLICT`；`DataError→MODEL_SCHEMA_INVALID`；`OperationalError/InterfaceError/sa TimeoutError/TimeoutError/OSError → DEPENDENCY_UNAVAILABLE(retryable=True)`；其它 `DBAPIError→DEPENDENCY_UNAVAILABLE`；`StatementError→MODEL_SCHEMA_INVALID`。文档明确写路径不自动重放：I/O 失败后调用方须重读最新 row_version 再决策，冲突以 STALE_FENCE 返回。`save` 边界校验 resource_kind/key/version/schema_ref 长度；`start_rollout` 边界校验 agent_key/baseline_ref≤256/rollback_condition≤512；`opt_in_agent` 校验 agent_key（R1-09）。 | 新增 `tests/integration/test_wp018_r1_remediation_pg.py::test_r1_db_io_failure_maps_to_retryable_release_error`（真实错误库名→OperationalError 捕获为 ReleaseError DEPENDENCY_UNAVAILABLE、retryable=True、correlation_id=cid-r1-io 与 cid-r1-io-w，`__cause__` 为 OperationalError）、`test_r1_overlong_inputs_boundary_typed_errors_not_dataerror`（200 字符 resource_key、300/600 字符 rollout 字段→MODEL_SCHEMA_INVALID 且无灰度脏行）。 |
| **R1-04**（A18 H-02） | `config_schema` 无 tenant_id，全局命名空间可被他租户抢占/共用 | `ConfigSchema` 注册表与 `_schemas` 全部按 `(tenant_id, schema_id, version)`；`register_config_schema(tenant_id, ...)`/`_require_schema(tenant_id,...)`/`validate_config_revision`（按 revision.tenant_id）/`publish_config_revision`/`validate_local_overrides(tenant_id,...)`/`apply_local_overrides(tenant_id,...)` 全带租户；迁移 0006 直接改 `config_schema` 增 `tenant_id NOT NULL`，唯一索引改 `ux_config_schema_tenant_version (tenant_id,schema_id,version)`（0006 未合入无生产数据）；PG `_load_state` 按 `WHERE tenant_id=:t` 装载 schema；`_flush_state` 插入带 tenant_id。 | 内存：`test_wp018_r1_remediation.py::test_schema_registry_tenant_isolated`；真实 PG：`tests/integration/test_wp018_r1_remediation_pg.py::test_r1_config_schema_tenant_isolated_on_real_pg`、`test_r1_0006_has_tenant_scoped_schema_and_schema_digest_column`（信息模式列/唯一索引）。 |
| **R1-05**（A18 H-03） | ID-only 读写 API 仅凭 UUID 跨租户可读/写/发布/撤销/配置/灰度 | 内存 `ReleaseService`：ID-only 方法加可选 `tenant_id` 可信作用域参数，`get`/`get_rollout`/`get_config_revision` 统一 `_check_tenant_scope`，跨租户按“不存在或不在当前租户作用域”拒绝且不改状态（保留旧没传 tenant 的离线基线语义并明确非生产）。**PG 生产门面**：构造 `PgReleaseService(..., tenant_id=UUID)` 绑定可信调用方租户（或显式 tenant 方法）；未绑定时所有 ID-only 入口直接 `ACL_DENIED`（不查库、不透露存在性）；绑定后 SQL 用 `WHERE id=:id AND tenant_id=:t`；已绑定 T2 的门面访问 T1 对象 → VERSION_CONFLICT，显式 tenant 方法与作用域不符 → ACL_DENIED。PG 包装层把 `tenant_id=self._tenant_scope` 传入内存服务复核。 | 内存：`test_memory_tenant_scope_denies_cross_tenant_and_keeps_state`；真实 PG：`test_r1_id_only_without_scope_denied_and_cross_tenant_ids_rejected`（21 个未绑定作用域 ID-only 调用全部 ACL_DENIED；T2 绑定门面读/validate/publish/suspend/revoke/get_rollout/complete/cancel/get+publish+revoke config 全部 VERSION_CONFLICT；T1 状态/binding/灰度/审批保持）。 |
| **R1-06**（A18 M-02） | 公开 API 的 `now` 可被调用方任意传入，绕过审批过期/观察期 | `ReleaseService`/`PgReleaseService` 构造可注入 `Clock`（缺省 `SystemClock`）。新增 `_resolve_now`：SystemClock 下只接受 None 或恰好等于可信时钟的 now；不等的 now → `ReleaseError(MODEL_SCHEMA_INVALID)`“不接受外部 now 覆盖服务端可信时钟”。仅测试注入的 `FrozenClock` 可保留按调用 `now` 的便捷语义（用于控制观察期/过期时间）；`PgReleaseService` 把构造 clock 传给内部内存服务。所有含 now 的方法（approve/publish/rollback/opt_in_agent/start_rollout/resolve_for_agent/complete/cancel/resume/report_baseline/rollback_agent/pin_for_run/resolve_for_run/approve+publish_config）均经 `_resolve_now`。 | `test_wp018_r1_remediation.py::test_system_clock_rejects_external_now_override`、`test_frozen_clock_advance_controls_expiry_and_observation`；security：`test_wp018_r1_now_cannot_bypass_expiry_on_default_clock`；PG：`test_r1_pg_default_clock_rejects_now_override`。原有用例改用注入 `FrozenClock(NOW)`（原断言不改）。 |
| **R1-07**（A18 L-01） | `pattern` ReDoS 灾难性回溯 + 无输入上限 | `ConfigFieldSpec` 增 `max_length`(string)、`max_items`(array)；`check_value_issues` 强制上限（缺省 DEFAULT_MAX_STRING_LENGTH=4096、DEFAULT_MAX_ARRAY_ITEMS=256、object 键 256）；`validate_config_issues` 整配置 JSON ≤262144 字符；`validate_schema_issues` 拒绝 >256 字符 pattern、嵌套量词/分支量词/相邻量词组、超大 `{m,n}`（>1000）、字段数 >128、超长 schema id/version/字段名、上限用于错误类型；字段名极窄 snake_case。 | `test_wp018_r1_remediation.py::test_schema_rejects_dangerous_pattern_and_length_limits`；security `test_wp018_r1_redos_pattern_and_oversized_values_rejected`（`(a+)+$`/`([a-z]+)*$`/`(a|aa)+$`/5000 字符 pattern 注册即 MODEL_SCHEMA_INVALID；超长字符串/数组/默认上限配置拒绝）。 |
| **R1-08**（A18 L-03） | `report_baseline_result` 在旧版本活检抛非 ReleaseError 的 DomainError 时异常外泄、灰度留 OBSERVING | `_rollback_block_reason` 捕获 `DomainError`（含非 ReleaseError）→ 返回脱敏原因（`exc.message` 可含仅诊断文本）；其它 `Exception` → `"旧版本实时校验不可用: <类型名>"`；`report_baseline_result(passed=False)` 无论旧版检查结果如何都写 `AUTO_STOPPED` + `rollback_blocked_reason`，不抛异常、不再分流候选。 | `test_wp018_r1_remediation.py::test_baseline_failure_autostop_when_probe_raises_domain_or_runtime_error`（ACL_DENIED DomainError 与 RuntimeError 两路）；security `test_wp018_r1_probe_domain_error_still_autostops_rollout`。 |
| **R1-09**（A16 O-036-02） | `opt_in_agent(tenant,"",…)` 裸 pydantic ValidationError | `opt_in_agent` 边界校验 agent_key 非空/非空白/≤128 → `ReleaseError(MODEL_SCHEMA_INVALID)`；`start_rollout` 同步长度上限。 | `test_wp018_r1_remediation.py::test_opt_in_agent_invalid_agent_key_is_typed_error`；PG `test_r1_overlong_inputs_boundary_typed_errors_not_dataerror`（空 agent_key）。 |
| **R1-10** 观察项 | A17 OBS-01..08、A18 OBS、A15 O-046-01/02、A16 O-036-03 可低成本处理 | 见第 5 节逐条（修/不修 + 理由）。 | 对应测试/说明。 |

## 2. 关键行为变化 / 兼容边界（交付给复核方）

- **schema API 签名（H-02 要求）**：`register_config_schema(tenant_id, schema, ...)`、`validate_local_overrides(tenant_id, schema_id, schema_version, overrides, ...)`、`apply_local_overrides(tenant_id, schema_id, schema_version, base_config, overrides, ...)`、PG 同名包装同样带显式 `tenant_id`；`_require_schema(tenant_id, ...)`。旧 A17/A18/A15 探针脚本直接调用旧单参签名会 `TypeError`（签名已按 R1-04 显式租户化），其探针语义已由 R1 新测试等价覆盖（隔离、拒绝、摘要绑定）。
- **schema_ref 语义**：`schema_ref` 非空即必须为本租户已注册 schema；无 schema 的旧 workflow 清单（既有 14 例）保持兼容。`schema_digest` 写入 manifest 并纳入内容摘要、审批、固定闭包。
- **可信租户作用域**：PG 生产门面必须 `PgReleaseService(engine, tenant_id=<可信调用方租户>, ...)`；未绑定 ID-only 一律 `ACL_DENIED`。内存 `ReleaseService` 的旧 ID-only 形态保留为离线单测兼容路径，已标注非生产；内存方法传 `tenant_id` 即启用作用域校验。
- **时钟**：生产缺省 `SystemClock`；`FrozenClock` 仅用于测试注入，不属生产 JSON/RPC 参数；公开 `now` 参数仅作既有测试兼容，在 SystemClock 下传不一致值即 `MODEL_SCHEMA_INVALID`。
- **R1 后配置模型**：`ReleaseManifest`/`ManifestDependency` 等 13 个合同模型设 `extra="forbid"`（A17 OBS-08/A18 O-08 的静默丢字段已关闭）；`schema_digest`、`max_length`、`max_items` 新增字段均在 pydantic 合同内。
- **迁移 0006**：`config_schema.tenant_id`、唯一索引 `ux_config_schema_tenant_version (tenant_id, schema_id, version)`、`release_manifest.schema_digest`；仍为 down_revision=0005 单 head、可逆（0003 时代旧 digest 行按新校验 fail-closed，无生产写入方，未回填，已在迁移 docstring 说明）。

## 3. 改动文件与行数（`git diff --cached --numstat`，不含本证据）

| 文件 | + | − |
|---|---:|---:|
| `migrations/versions/0006_releases_wp018_config_rollout.py` | 20 | 11 |
| `src/industrial_ai/platform/releases/config_schema.py` | 259 | 29 |
| `src/industrial_ai/platform/releases/contracts.py` | 21 | 13 |
| `src/industrial_ai/platform/releases/pg_store.py` | 233 | 84 |
| `src/industrial_ai/platform/releases/service.py` | 458 | 145 |
| `tests/contract/test_wp018_release_contract.py` | 7 | 6 |
| `tests/integration/test_wp018_r1_remediation_pg.py`（新） | 447 | 0 |
| `tests/integration/test_wp018_release_pg_integration.py` | 57 | 29 |
| `tests/security/test_wp018_release_security.py` | 244 | 30 |
| `tests/unit/test_releases.py` | 9 | 8 |
| `tests/unit/test_wp018_r1_remediation.py`（新） | 619 | 0 |
| `tests/unit/test_wp018_release_core.py` | 59 | 39 |
| `tests/unit/test_wp018_rollout.py` | 4 | 3 |

- 原 14 个 `tests/unit/test_releases.py` 用例**断言不变**；仅把 `ReleaseService()` 改为 `ReleaseService(clock=FrozenClock(NOW))`（可信时钟要求），未删/跳过/弱化任何断言。
- 其余 WP-018 自有测试仅同步新语义：schema API 显式租户、schema_ref/依赖 fixture 注册真实 ConfigSchema、FrozenClock 注入、PG 门面绑定 tenant_id/clock；原断言强度保留。
- 新增测试：unit 13 例（`test_wp018_r1_remediation.py`）、security +4 例（原 86→90）、integration +6 例（`test_wp018_r1_remediation_pg.py`）；total 新增 23 例。
- 未改冻结域：`specs/**`、`execution/**`（未写 LEDGER/HANDOFF）、`PACKAGE_MANIFEST.sha256`、`pyproject.toml`、`uv.lock`、`tests/conftest.py`、`tools/**`；未 push / 未切主仓 / 未动他人 worktree。

## 4. 命令与退出码（真实执行，2026-12-26；隔离环境）

环境：Python 3.14.5；PostgreSQL 16.14；Redis 5.0.14.1；隔离 PG 库 **`ds0042_wp018_r1`**（新建，`alembic current=0006 (head)`）；Redis **db11**（未 FLUSH 共享 db/未触碰他人数据）。

| 命令 | 退出码 | 结果 |
|---|---:|---|
| `uv run pytest tests/unit -q`（按派单，**不设置**集成库环境变量） | 0 | **575 passed**, 1 warning（基线 562 + R1 新增 13；0 failed / 0 skipped） |
| `uv run pytest tests/contract -q` | 0 | **75 passed**（0 failed / 0 skipped） |
| `uv run pytest tests/security -q` | 0 | **90 passed**（原 86 + R1 安全 4；0 failed） |
| `INDUSTRIAL_TEST_PG_URL=…/ds0042_wp018_r1 INDUSTRIAL_DATABASE_URL=…/ds0042_wp018_r1 INDUSTRIAL_TEST_REDIS_URL=redis://localhost:6379/11 uv run pytest tests/integration -q -m integration` | 0 | **110 passed**, 1 warning（原 104 + R1 新增 6；0 failed；含 `test_pg_persistence` upgrade→downgrade base→upgrade head） |
| `uv run ruff check src tests tools migrations` | 0 | `All checks passed!` |
| `uv run mypy` | 0 | `Success: no issues found in 54 source files` |
| `uv run python tools/check_comments.py` | 0 | 注释规范检查 PASS |
| `uv run python tools/check_architecture.py` | 0 | 分层架构检查 PASS |
| `uv run python tools/check_secrets.py` | 0 | 密钥扫描 PASS |
| `uv run python tools/validate_starter.py --self-test` | 0 | Negative fixture checks: 4；Static package PASS（27 modules/156 steps/368 cases/17 gates） |
| `uv run alembic heads` / `current` / `downgrade 0005` / `upgrade head` / `current`（`INDUSTRIAL_DATABASE_URL=…/ds0042_wp018_r1`） | 0 | `0006 (head)` → downgrade 0005 成功 → upgrade head 成功 → `0006 (head)`（单 head、可逆） |
| `git diff --check` | 0 | 无空白/行尾问题（变更文件已统一 LF，无 BOM） |
| `git status --porcelain -- specs execution PACKAGE_MANIFEST.sha256 pyproject.toml uv.lock tests/conftest.py` | 0 | 空（冻结域未改） |
| A17 `probe_db_io_error.py`（只读复核脚本，针对整改后代码运行） | 0 | 输出：`DomainError -> ReleaseError DEPENDENCY_UNAVAILABLE True cid-io`（原为 RAW OperationalError） |

**探针说明（如实）**：A17 `probe_review.py` / A18 `probe_inmem.py` / A18 `probe_extra.py` 等旧探针直接调用旧的无 tenant 的 `register_config_schema(schema)` / `validate_local_overrides(...)` 签名，按 R1-04 改为显式租户签名后会得到 `TypeError`（签名不匹配，而非绕过成功）；其断言语义（后缀/嵌套拒绝、schema_ref 未注册/不一致拒绝、ReDoS、auto-stop、now 篡改、跨租户 UUID）已由新增 R1 测试逐项覆盖。未改他人探针文件。

## 5. R1-10 观察项逐条（修 / 不修 + 理由）

**已修（低成本）**
- A17 OBS-05：删除死代码 `_find_in_resource`。
- A18 O-05：`ConfigRevision.compute_digest()` 纳入 `schema_id/schema_version/schema_digest`（改绑 schema 即审批/内容摘要失效）；新增 `test_schema_digest_and_content_digest_cover_schema_binding`。
- A15 O-046-01：观察期已结束后 `PAUSED` 灰度允许 `complete_rollout`（状态机从只看 OBSERVING 改为 OBSERVING/PAUSED + 期满）；新增 `test_paused_rollout_can_complete_after_observation_end`。
- A15 O-046-02：`analyze_impact` / `analyze_impact_for_agent` 对非 PUBLISHED 候选拒绝（REVOKED→REVOKED，其余→VERSION_CONFLICT）；新增 `test_impact_analysis_rejects_revoked_or_draft_candidate`。
- A17 OBS-07（部分）：overrides 返回深拷贝；合同模型 `extra="forbid"`（静默丢字段关闭）；config dict 的深不可变仍未做（实时 digest 重算已 fail-closed）。
- A18 O-08：`extra="forbid"`（同上）。
- A16 O-036-03：由 R1-01 归一化修复：`custom.budget` 等 `.` 路径被 `normalize_field_name` 拆分并命中受保护语义（测试覆盖）。

**不修 / 保留并说明边界**
- A17 OBS-01（旧 digest 行）：0003 时代旧 `content_digest` 为旧算法值，新校验按摘要不一致 fail-closed 拒绝；无生产写入方故不回填，迁移 docstring 已注明。不静默放行旧行。
- A17 OBS-02 / A18 O-07：PG 读路径仍用租户级 `SELECT … FOR UPDATE`（同租户读写串行）；本轮未做只读路径快照优化/压测，属性能观察，不影响正确性/权限；后续容量阶段优化。
- A17 OBS-03：`resolve_for_agent(traffic_key="")` 默认仍为单一桶；分桶公式确定性不变，调用方必须为每个请求传唯一 traffic_key；未强制拒绝空 key 以兼容既有调用。
- A17 OBS-04 / A18 O-01：`authorization_probe` 默认仍为 None（离线测试依赖）；实时权限活检需生产装配注入真实 M01 端；`PgReleaseService` 租户作用域已关闭 ID-only 后门（R1-05）。`expected_row_version=None` 的 CAS opt-in 默认保留以兼容既有 14 例/既有 API；调用方应始终传 expected，PG 有行锁与 row_version CAS 兜底不丢更新。
- A17 OBS-06 / A18 O-02/O-03/O-04：发布动作写 M01 audit_event 未做（非本包必需）；config 明文按设计存 PG、secret 仍走 secret manager；0006 回退丢新表数据属迁移回退预期；state 无 DB CHECK/DB 越权写仍按既有设计。均非安全阻断项。
- A17 OBS-08：实时活检仍只对顶层 manifest 调用 probe（不对每个 pinned 依赖逐个调用），依赖靠注册表摘要/闭包/状态实时校验；按依赖逐个 ACL 活检需要更丰富 principal/action 端口，留待 M01/M09 集成。A18 O-06 内存服务无锁，仅离线单测使用（非生产路径）。

## 6. 未验证边界

- 仅工程自检，不宣称 PASS / 验收；未写 `execution/LEDGER.json`（A01 回填）、未改 HANDOFF、未跑 A16/A18/A04 独立复验。
- 未真实外发、未调用真实 LLM/Embedding/Reranker、无真实客户数据/生产审批；全部 fixture 为人工构造虚构数据。
- M09 runtime 仍只是 API 级 `pin_for_run`/`resolve_for_run`（未接入实际运行链路）；未新增 HTTP/OpenAPI 路由；未做 M01 audit_event 写入。
- 并发/性能：真实两线程 CAS、并发门禁等沿用/新增集成测试；未做高并发/长事务/死锁/连接池耗尽压测；租户级 FOR UPDATE 读写串行是已知性能观察。
- Redis 仍为 PG 权威之上的 best-effort 撤销信号（未做多实例 pub/sub 消费/分区故障演练）；Redis 不可用不影响 PG 实时 REVOKED。
- 迁移仅在隔离 PG 16.14 做 up/down/up；未做生产窗口/备份恢复演练。
- 旧探针（A17/A18/A15）原样脚本使用旧无 tenant schema API，需按新签名改调参后才能复跑；未修改他人探针文件。

## 7. 自检结论

- 实现：R1-01～R1-09 全部真实代码修复；R1-10 中多项低成本观察已修，其余逐条列明不修理由与边界。
- 验证：unit **575 passed**、contract **75 passed**、security **90 passed**、integration **110 passed**（隔离 PG `ds0042_wp018_r1` + Redis db11）；ruff / mypy / check_comments / check_architecture / check_secrets / validate_starter 全部 exit 0；alembic 0006 head + up/down/up 成功；A17 DB I/O 探针输出 ReleaseError。
- **自检通过 ≠ PASS / 验收**：WP-018 R1 复核/STEP-036 验证/最终验收仍由 A16/A17/A18/A04 决定。
