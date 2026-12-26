# DS-0042｜STEP-035 WP-018 联合发布与配置实施证据

- 执行者：A13 Python 开发智能体·DS
- 时间：2026-12-26（UTC+08:00）
- 基线：`origin/master` = `ddfbd302e7ca47c2d86e06ae77f1b0783fbe7209`（PR#2 合并后；父 `b45d21c` / `8071cac`）
- worktree：`C:\Users\s\Doubao\chats\2026-12-22\new-chat\enterprise-agent-team\workspace\ds\A13-python\worktrees\DS-0042`
- 分支：`feat/ds-DS-0042-step-035-wp-018-impl`（仅本地提交，**未 push**）
- 结论先行：**STEP-035 WP-018 实施与工程自检完成（仅自检，不宣称 PASS / 验收；最终判定权在 A04）**。实现 ConfigRevision/config schema、全传递依赖固定、审批 digest/有效期、逐 Agent opt-in 绑定与灰度、独立影响分析、在途运行固定、实时安全停用/权限活检、受保护字段不可局部覆盖；补齐 PostgreSQL 持久化（迁移 0006）与 Redis 撤销派生信号。既有 releases 14 个单测保持通过（未删除/跳过/放宽）。

## 1. 基线与范围核对

| 项 | 实际值 |
|---|---|
| 只读复核 | `git fetch origin` → `origin/master` = `ddfbd302e7ca47c2d86e06ae77f1b0783fbe7209`；主工作区分支 `feat/ds-KB-0002-s02-governance-gate` 未切/未改 |
| worktree 创建 | `git worktree add -b feat/ds-DS-0042-step-035-wp-018-impl <worktree> origin/master`（此前该路径不存在，0 既有改动） |
| 环境 | Python 3.14.5（uv 0.11.20，本地新建 `.venv`）；PostgreSQL 16.14；Redis 5.0.14.1 |
| 隔离集成库 | 新建 `ds0042_wp018`（`alembic heads`=`0006 (head)`）；Redis `db11`（初始空，未清共享 db）；未触碰其它库/他人数据 |
| 冻结域 | `git diff --cached --name-only -- specs execution PACKAGE_MANIFEST.sha256 pyproject.toml uv.lock tests/conftest.py` = 空；**未写** `execution/LEDGER.json`/`HANDOFF.md` 等 |
| 改动边界 | 仅 `src/industrial_ai/platform/releases/**`、新增 WP-018 专属测试（unit/contract/security/integration 的 `test_wp018_*`）、`migrations/versions/0006_*.py`、本证据 |
| 依赖/锁 | 未改 `pyproject.toml`/`uv.lock`，未引入新依赖（`redis` 为既有依赖） |

## 2. Gap 分析（基线现状 vs M04 / TC-018）

| 能力/合同点 | 基线现状（`service.py` 骨架） | 差距 | 本次处理 |
|---|---|---|---|
| ConfigRevision | 无此合同对象 | M04 拥有对象缺失，配置无草稿→验证→审批→发布生命周期 | 新增 `ConfigRevision` + 服务全生命周期 + PG `config_revision`/`config_binding` 表 |
| config schema | 仅 `schema_fields: set[str]` 判“必需字段存在” | 无类型/枚举/范围/pattern/数组/未知字段校验；无能力校验 | 新增 `ConfigSchema`/`ConfigFieldSpec`/`config_schema.py`；类型/必填/枚举/范围/正则/数组元素/未知字段 + 依赖闭包能力匹配；非法 → `MODEL_SCHEMA_INVALID` |
| 全依赖固定 + hash | 只检查直接依赖存在/撤销/循环/主版本；digest 只覆盖直接依赖声明 | 未固定传递闭包、无闭包摘要；不校验依赖已发布/schema/能力 | `_collect_closure` 递归解析全部传递依赖，校验缺失/循环/未发布或暂停/撤销/主版本/schema/能力/摘要；固定 `pinned_closure` + `closure_digest` 并纳入 `compute_digest()`；发布前重解析比对闭包漂移 |
| 审批 | 仅内存字段，无到期/持久化；“审批 digest 一致”只在发布时比 config | 审批未持久化时间/有效期；无审批时摘要完整性检查；无闭包漂移绑定 | 审批校验 digest 完整性并绑定 `approved_digest`；发布校验 digest/有效期/闭包；PG 增补 `approved_by/approved_at/approval_expires_at` 落库 |
| 撤销复用/回滚 | `save` 跳过 REVOKED 允许同版本重登记；`rollback` 允许 SUSPENDED；撤销只查自身状态 | 撤销版本可被复用/恢复；暂停版本可被回滚当作合法目标 | 版本唯一身份不可复用（含 revoked）；`rollback`/`rollback_agent`/`rollback_config` 仅 PUBLISHED 且实时合法；撤销不可逆、重复撤销幂等 |
| 依赖撤销实时性 | `resolve_active` 只看顶层 manifest 状态；子依赖撤销后活跃父版本可能继续解析 | 违反“安全停用实时生效” | 每次解析重跑闭包校验（REVOKED/VERSION_CONFLICT）、摘要一致性；失败即拒绝，不信任旧绑定 |
| 逐 Agent 灰度/绑定 | 只有租户级 `ActiveBinding`；无 Agent 维度 | 无逐 Agent 灰度、无流量/观察期/基准/回滚条件、无影响分析 | `AgentBinding` + `ReleaseRollout`：显式 opt-in、确定性流量分桶、观察期、暂停/恢复/取消、基准失败 AUTO_STOPPED（不恢复失效旧版本）、逐 Agent `ImpactReport`/`AgentImpact` |
| 在途固定 | `resolve_active` 每次读当前活跃版本，升级后漂移 | 违反“在途旧版本不漂移” | `pin_for_run`/`resolve_for_run` + `run_release_pin`：首次固定幂等，后续扩量/改绑/共享升级不改变；实时撤销/活检仍生效 |
| 权限活检 | 无实时权限检查端口 | 固定 manifest 后撤权无法生效 | 可选 `authorization_probe`，每次解析（含固定运行）强制调用；False/异常 fail-closed 为 `ACL_DENIED`，DomainError 原样传播；security 测试注入真实 M01 `AclEvaluator` |
| 局部配置覆盖 | 无 | 安全/权限/版本/分级/预算/审计/外部 API 可被局部覆盖的风险 | `ConfigSchema.overridable_fields` 白名单 + `PROTECTED_FIELD_ROOTS` 双重拒绝：schema 注册与 override/apply 均 `ACL_DENIED`；`validate_local_overrides`/`apply_local_overrides` |
| TypedError | `DomainError` 有 code/retryable/details，无关联 ID | 规格要求可重试性 + 关联 ID | 新增 `ReleaseError(DomainError)`：保留冻结 `ErrorCode`/retryable，补 `correlation_id`（属性 + `to_problem()` 顶层 + details） |
| 持久化 | 纯内存 dict；0003 只有旧 `release_manifest`/`active_binding` 列 | 重启丢失、审批/闭包/灰度无真源、并发 CAS 仅内存判定 | 新增 `PgReleaseService`（同一套内存规则 + PG 事务覆盖层），新增迁移 0006：6 张表 + `release_manifest` 可空增补列；`FOR UPDATE` 装载 + `WHERE row_version=` CAS 写回，冲突 `STALE_FENCE` |
| Redis | 无使用 | 集成设施要求隔离 Redis；跨实例撤权通知缺失 | `RevocationSignalChannel`：`revoke` 提交 PG 后 best-effort `SADD + PUBLISH`（派生通知）；解析仍以 PG 为权威，Redis 不可用不影响撤权实时性 |
| 迁移 | 0003/0004/0005 已占；head=0005 | 需要新 revision 且可逆、不破既有集成断言 | 新增 `0006_releases_wp018_config_rollout.py`（down_revision=0005）：upgrade/downgrade 成对；既有 `test_pg_persistence`（动态 head 断言）与全量集成 104 passed |
| 既有 14 单测 | — | 不得删/跳过/放宽 | `tests/unit/test_releases.py` 未改，14/14 通过 |

## 3. 改动清单（与 staged numstat 一致）

| 文件 | +/− | 变更摘要 |
|---|---:|---|
| `src/industrial_ai/platform/releases/errors.py`（新） | +58 | `ReleaseError`：冻结 ErrorCode + retryable + `correlation_id`（details 同步写入） |
| `src/industrial_ai/platform/releases/contracts.py`（新） | +433 | 合同对象：`ReleaseManifest` 扩展（schema_ref/capabilities/required_capabilities/pinned_closure/closure_digest）、`PinnedDependency`、`ConfigSchema`/`ConfigFieldSpec`、`ConfigRevision`、`ConfigBinding`、`AgentBinding`、`ReleaseRollout`/`RolloutState`、`RunReleasePin`、`AgentImpact`/`ImpactReport`、`AuthorizationProbe`、规范 digest |
| `src/industrial_ai/platform/releases/config_schema.py`（新） | +233 | 纯校验：必需/类型/枚举/范围/pattern/数组/未知字段；受保护字段判定；schema 自身/白名单校验；覆盖校验; 问题只含字段名不含值 |
| `src/industrial_ai/platform/releases/service.py`（改） | +1966 / −255 | `ReleaseService` 扩展：全依赖闭包固定与兼容性、approval/expiry、`resume`、逐 Agent opt-in、灰度生命周期、流量分桶、影响分析、运行固定、实时权限活检、ConfigRevision/Schema/overrides、`ReleaseError` 全量接入；原 14 单测口径保持 |
| `src/industrial_ai/platform/releases/pg_store.py`（新） | +1368 | `PgReleaseService`：每方法单事务装载→内存规则→差异写回；`FOR UPDATE` + `row_version` CAS；模型↔行映射；Redis 撤销信号 best-effort |
| `src/industrial_ai/platform/releases/signals.py`（新） | +61 | `RevocationSignalChannel`（SADD + PUBLISH；仅标识/时间，无原文/secret） |
| `src/industrial_ai/platform/releases/__init__.py`（改） | +34 / −3 | 导出全部新公开合同对象与 `PgReleaseService` |
| `migrations/versions/0006_releases_wp018_config_rollout.py`（新） | +232 | 6 张表：config_schema/config_revision/config_binding/agent_binding/release_rollout/run_release_pin；`release_manifest` 8 个可空增补列；可逆 downgrade |
| `tests/unit/test_wp018_release_core.py`（新） | +656 | 18 例：ConfigRevision/schema/覆盖、全依赖闭包与反例、审批/CAS/回滚、ReleaseError 合同 |
| `tests/unit/test_wp018_rollout.py`（新） | +514 | 10 例：共享升级不影响未订阅、灰度分桶/观察期/CAS/暂停恢复取消/基准自动停止、在途固定、权限活检、逐 Agent 回滚 |
| `tests/contract/test_wp018_release_contract.py`（新） | +344 | 8 例（contract 轨）：合同字段/枚举/冻结、digest 敏感性、生命周期、schema/ConfigRevision、灰度必备字段、影响分析/固定、TypedError problem |
| `tests/security/test_wp018_release_security.py`（新） | +471 | 12 例（security 轨）：逐项反例（缺失/循环/不兼容/撤销/过期/漂移/不漂移/共享升级/停用/复用/回滚）、真实 M01 ACL 活检、受保护字段覆盖拒绝、错误不回显原文 |
| `tests/integration/test_wp018_release_pg_integration.py`（新） | +559 | 6 例（integration 轨，隔离 PG + Redis）：0006 head 表/列、PG 全生命周期与闭包落库+撤销、并发发布 CAS 唯一胜者、Agent/灰度 CAS fence、灰度/固定/影响分析/自动停止+Redis 信号、撤销复用/合法回滚 |
| `evidence/step-035-wp-018-implementation.md`（新） | 见提交 | 本证据 |

合计 14 个文件（含本证据）：新增 12，修改 2（`service.py`、`__init__.py`）——按 `git show --stat` 为准。

## 4. 关键设计与安全语义

- **审批绑定 digest**：`content_digest = compute_digest()` 覆盖 config/直接依赖声明/schema_ref/capabilities/required_capabilities/pinned_closure；`approved_digest` 绑定该值；发布时重新计算并重解析闭包，任一漂移 → `APPROVAL_REQUIRED`。状态/审批人变化不改变内容 digest。
- **全依赖固定**：`pinned_closure` 为去重稳定排序的 (kind,key,version,manifest_id,content_digest) 元组，附 `closure_digest`；发布/解析时用当前依赖行重新解析比对，缺失→`VERSION_CONFLICT`（“缺失”），循环→“循环”，主版本/schema/能力不兼容→`VERSION_CONFLICT`，已撤销→`REVOKED`。
- **CAS 语义**：`expected_row_version=None` 沿用基线“无条件切换”；给定整数时必须等于当前绑定 row_version（首次=0），否则 `STALE_FENCE` 且不写任何状态。PG 事务对租户相关行 `SELECT ... FOR UPDATE`，写回 `WHERE row_version=<装载时版本>`；rowcount=0 → `STALE_FENCE`，异常整体回滚。真实并发（两线程携带同一 expected=1 发布 v2/v3）仅一个成功，最终 row_version=2 只指向胜者。
- **灰度**：显式 `AgentBinding` 才是解析来源；租户级 `ActiveBinding` 切换不影响已有 Agent 绑定；未订阅 Agent 解析报 `VERSION_CONFLICT`。`start_rollout` 强制显式 `traffic_percent`(1..100)、`observation_seconds`(>0)、`baseline_ref`、`rollback_condition`；观察中按 `sha256(tenant|agent|kind|key|rollout_id|traffic_key) % 100 < percent` 确定性分桶；观察期未满完成 → 拒绝；完成才 CAS 改绑；`report_baseline_result(passed=False)` → `AUTO_STOPPED`，记录旧版本可否回滚（`rollback_blocked_reason`），若旧版本已撤销则解析 `REVOKED`，绝不恢复失效权限。
- **在途固定**：`pin_for_run` 首次解析后写 `run_release_pin`（唯一 tenant+run+kind+key），重复调用幂等返回首次固定版本；`resolve_for_run` 不重算灰度/绑定，但仍实时检查 state/digest/闭包/权限活检 → 撤销立即 `REVOKED`。
- **停用实时生效**：`_assert_manifest_live` 每次解析执行：REVOKED→`REVOKED`；SUSPENDED/非 PUBLISHED→`VERSION_CONFLICT`；内容或闭包摘要不一致→`VERSION_CONFLICT`；依赖闭包重新解析（撤销依赖→`REVOKED`）；最后调用权限活检（False/异常→`ACL_DENIED` fail-closed）。`revoke` 幂等且不可逆；被撤销版本不可 `save` 复用、不可 `opt_in`、不可回滚/恢复。
- **受保护局部配置**：`PROTECTED_FIELD_ROOTS`（security/permissions/acl/data_classification/data_level/budget/quota/audit/external_api/egress/approval/version/...）+ `system.*`/`platform.*`/`_*`；schema 白名单含受保护/未声明字段在注册时拒绝；`validate_local_overrides` 与 `apply_local_overrides` 均拒绝受保护与非白名单字段（`ACL_DENIED`）。
- **错误**：所有发布域失败走 `ReleaseError`（`DomainError` 子类）：`code`（冻结枚举）、`message`、`details`（脱敏，仅字段名/原因）、`retryable`（默认按既有 `RETRYABLE_BY_DEFAULT`，显式覆盖）、`correlation_id`（调用方可传；problem 顶层 + details）。
- **PG 限制**：`PgReleaseService` 在内存规则外只负责装载/写回与事务；每个公开方法与 `ReleaseService` 同名同签名（见 `pg_store.py`）。装载为租户级行锁，适合当前数据量；生产性能压测未做（见第 7 节）。
- **迁移 0006**：无删除/无破坏性变更；`release_manifest` 只加可空列（旧行/0003 原始插入路径仍可用）；`downgrade 0005` 逆序删表删列，已实测可再 `upgrade head`。
- **行为收紧（相对骨架，无既有测试依赖被放宽）**：依赖必须 PUBLISHED 才算可用；`rollback` 不再允许 SUSPENDED 目标；REVOKED 版本不再允许同版本重新登记。

## 5. Case ↔ 实现 ↔ 测试映射（WP-018 六个工程必需 Case）

### 5.1 TC-018-POS（OFFLINE，工程必需）→ 自检通过
- ConfigRevision/config schema：`tests/unit/test_wp018_release_core.py::test_config_revision_full_lifecycle_and_resolve`、`test_manifest_validate_with_config_schema_and_required_capabilities`、`test_apply_local_overrides_merges_whitelist_and_rejects_protected`。
- 全传递依赖固定：`test_transitive_dependencies_fully_pinned_with_hashes`（provider←embed←workflow 三层，闭包含深层）。
- 审批/发布/回滚：`test_manifest_lifecycle_digest_binding_contract`（contract）、`test_rollback_cas_and_only_published_target`；灰度：`test_rollout_traffic_bucketing_and_completion`、`test_pause_resume_cancel_and_baseline_auto_stop`。
- 在途固定/影响分析/活检：`test_inflight_run_pin_does_not_drift_but_revocation_wins`、`test_shared_upgrade_does_not_affect_unsubscribed_agents`、`test_authorization_probe_biopsy_is_live_even_for_pinned_run`。
- 约定：只验证本地算法/合同/控制分支，不证明真实容器、真实模型、真实客户或实际审批。

### 5.2 TC-018-NEG（OFFLINE，工程必需）→ 自检通过
- 并发 CAS：`test_expected_major_and_approval_drift_expiry_and_suspend`、`test_rollback_cas_and_only_published_target`（unit）；真实并发 `test_pg_concurrent_publish_cas_only_one_wins`、`test_pg_agent_binding_cas_conflict_and_rollout_completion_fence`（integration）。
- missing refs：`test_missing_dependency_refused`、`test_missing_transitive_dependency_refused`、`test_unpublished_draft_dependency_refused`；循环：`test_circular_dependency_refused`。
- 兼容：`test_incompatible_major_schema_and_capability_refused`、`test_expired_approval_and_digest_drift_refused`。
- 撤销复用：`test_revoked_version_never_reused`、`test_revoked_dependency_refused_at_validation_publish_and_resolve`、`test_revoked_version_cannot_be_reused_resurrected_or_rolled_back`。
- 在途固定版本：`test_inflight_pinned_old_version_does_not_drift`、`test_inflight_run_pin_does_not_drift_but_revocation_wins`。
- 权限活检：`test_authorization_probe_biopsy_is_live_even_for_pinned_run`、`test_real_m01_acl_biopsy_overrides_fixed_release`。
- 失败返回可诊断的 `ReleaseError`/`DomainError(ErrorCode)`，无假成功（非法灰度参数、未订阅 Agent、相同候选等均拒绝）。

### 5.3 TC-018-INTEGRATION-1（INTEGRATION，工程必需）→ 自检通过
`tests/integration/test_wp018_release_pg_integration.py` 6/6，真实 PostgreSQL 16.14（独占 `ds0042_wp018`，`alembic_version=0006`）+ 真实 Redis 5.0.14.1（`db11`，不清理共享库）：
- `test_wp018_schema_is_single_head_0006_with_new_tables`：0006 单 head/表/列；
- `test_pg_release_lifecycle_closure_and_revoke_persist_across_instances`：ConfigRevision/清单全生命周期 + 深层闭包 + 跨新实例 + 原始行回查 + 深层依赖撤销实时 REVOKED；
- `test_pg_concurrent_publish_cas_only_one_wins`：两线程同携 expected=1 → 唯一成功、另一 `STALE_FENCE`、row_version=2、胜者 PUBLISHED/败者仍 APPROVED；
- `test_pg_agent_binding_cas_conflict_and_rollout_completion_fence`：Agent 绑定/灰度完成 CAS 失效不覆盖；
- `test_pg_rollout_pin_autostop_and_redis_revocation_signal`：灰度分桶/影响分析/固定旧版本不漂移/基准失败自动停止/Redis 撤销信号（`revoked:<tenant>` 集合成员）+ 无 Redis 实例仍 PG 实时 REVOKED；
- `test_pg_revoked_version_reuse_and_rollback_never_resurrect`：撤销版本不可复用、不可回滚恢复、合法回滚 CAS。
另：`uv run pytest tests/integration -q -m integration` 全量 **104 passed**（含既有 `test_s02_platform.py` 的 release 持久化/CAS 与 `test_pg_persistence.py` 的 upgrade→downgrade base→upgrade head 迁移演练）。

### 5.4 TC-018-SECURITY-2（SECURITY，工程必需）→ 自检通过
`tests/security/test_wp018_release_security.py` 12/12（独立 security 轨，非用 offline 代替）：
`test_missing_dependency_refused`、`test_circular_dependency_refused`、`test_incompatible_major_dependency_refused`、`test_revoked_dependency_refused`、`test_expired_approval_and_digest_drift_refused`、`test_inflight_pinned_old_version_does_not_drift`、`test_shared_upgrade_does_not_affect_unsubscribed_agents`、`test_revoke_suspend_realtime_blocks_active_agent_pinned_and_dependency`、`test_revoked_version_cannot_be_reused_resurrected_or_rolled_back`、`test_real_m01_acl_biopsy_overrides_fixed_release`（真实 M01 `AclEvaluator`，撤权 policy_revision 1→2 后 `ACL_DENIED`，清单仍 PUBLISHED）、`test_local_overrides_cannot_override_platform_rules`、`test_errors_do_not_echo_config_values_or_secrets`。

### 5.5 M04-FUNC（CONTRACT，工程必需）→ 自检通过
`tests/contract/test_wp018_release_contract.py` 8/8：状态枚举封闭；Manifest/ConfigRevision/ConfigSchema/Rollout/Pin/ImpactReport 字段集与冻结；digest 对 config/deps/capabilities/schema_ref/pinned_closure 敏感、对状态/审批人不敏感；save→validate→approve→publish 全链输出与 digest 绑定；非法生命周期转换 typed error；灰度必备字段（tenant/agent/traffic/observation/baseline/rollback_condition）；逐 Agent 影响状态；TypedError problem 字段（code/message/retryable/details/correlation_id）。

### 5.6 M04-EDGE（SECURITY，工程必需）→ 自检通过
逐项独立断言见 5.4 对应测试函数（每个反例函数独立 `pytest.raises`，不以单个子断言覆盖其他分支）：
- 缺失/循环/不兼容（主版本、schema、能力）/已撤销依赖拒发；
- 在途旧版本不漂移（`test_inflight_pinned_old_version_does_not_drift` 等）；
- 共享升级不自动影响未订阅 Agent（`test_shared_upgrade_does_not_affect_unsubscribed_agents`）；
- 过期审批拒绝（`test_expired_approval_and_digest_drift_refused`）；
- 权限活检优先于固定 manifest（真实 M01 ACL）；
- 受保护字段不得局部覆盖；撤销版本不可复用/回滚恢复；错误不回显原文。

## 6. 命令与退出码（真实执行，2026-12-26）

| 命令 | 退出码 | 结果摘要 |
|---|---:|---|
| `git fetch origin`；`git rev-parse origin/master` | 0 | `ddfbd302e7ca47c2d86e06ae77f1b0783fbe7209` |
| `git worktree add -b feat/ds-DS-0042-step-035-wp-018-impl <worktree> origin/master` | 0 | worktree 起点 `ddfbd30…`，分支正确 |
| `uv sync`（首次 `uv run` 自动建 .venv） | 0 | Python 3.14.5；93 包；未改 `uv.lock` |
| `uv run alembic heads`（`INDUSTRIAL_DATABASE_URL=…/ds0042_wp018`） | 0 | `0006 (head)` |
| `uv run alembic upgrade head` | 0 | 0001→…→0006 全量成功 |
| `uv run alembic current` | 0 | `0006 (head)` |
| `uv run alembic downgrade 0005` → `uv run alembic upgrade head` | 0 / 0 | 降级到 0005 → 再升级 0006 成功（可逆） |
| `uv run pytest tests/unit -q`（按派单，**不设置**集成库环境变量） | 0 | **562 passed**, 1 warning（基线 534 + 新增 28；0 failed / 0 skipped） |
| `uv run pytest tests/contract -q` | 0 | **75 passed**（新增 8；0 failed） |
| `uv run pytest tests/security -q` | 0 | **86 passed**（新增 12；0 failed） |
| `uv run pytest tests/integration -q -m integration`（`INDUSTRIAL_TEST_PG_URL=…/ds0042_wp018`、`INDUSTRIAL_TEST_REDIS_URL=redis://localhost:6379/11`） | 0 | **104 passed**, 1 warning（含新增 6；0 failed；含迁移 up/down/up 既有演练） |
| `uv run pytest tests/integration/test_pg_persistence.py -q -m integration`（隔离库） | 0 | 4 passed（upgrade→downgrade base→upgrade head，动态 head 断言通过） |
| `uv run pytest tests/integration/test_s02_platform.py -q -m integration`（隔离库） | 0 | 随全量集成通过（release 持久化/CAS 既有断言未被 0006 打红） |
| `uv run ruff check src tests tools migrations` | 0 | `All checks passed!` |
| `uv run mypy` | 0 | `Success: no issues found in 54 source files` |
| `uv run python tools/check_comments.py` | 0 | `注释规范检查 PASS（模块/公开对象多行中文 Docstring，无伪注释/占位）` |
| `uv run python tools/check_architecture.py` | 0 | `分层架构检查 PASS（domain 纯净/contracts 无ORM/interfaces 不触infra/infrastructure 不触interfaces/全包 PEP649）` |
| `uv run python tools/check_secrets.py` | 0 | `密钥扫描 PASS（未发现硬编码密钥；secret 均经外部注入引用）` |
| `uv run python tools/validate_starter.py --self-test` | 0 | `Negative fixture checks: 4`；`Static package PASS \| modules=27 \| phases=13 \| work_packages=78 \| steps=156 \| requirements=150 \| cases=368 \| gates=17` |
| `git diff --check` | 0 | 无空白/行尾问题（已统一 LF，无 BOM） |
| `git diff --cached --name-only -- specs execution PACKAGE_MANIFEST.sha256 pyproject.toml uv.lock tests/conftest.py` | 0 | 空（冻结域未改；未写 LEDGER/HANDOFF） |

**如实记录的失败观察（非隐藏）**：有一次把集成环境变量 `INDUSTRIAL_DATABASE_URL`/`INDUSTRIAL_TEST_PG_URL` 带入 `uv run pytest tests/unit -q`，出现 `FAILED tests/unit/test_settings.py::TestEnvironmentSeparation::test_test_env_defaults_offline_db_and_broker`（1 failed, 561 passed）——该既有用例断言 test 环境默认 sqlite，而环境变量让 `load_settings()` 读到 PG URL。随后按派单要求**不设置这些变量**单独运行全量 unit：562 passed（并再重复 2 次仍 562 passed）。这是执行环境变量导致的既有配置断言失败，不是本次代码失败；evidence 记录以免隐藏红项。

## 7. 未验证边界 / 遗留

- **未宣称验收/PASS**：本证据仅为 A13 工程自检；未更新 `execution/LEDGER.json`（A01 回填）、未写 HANDOFF、未做 A16/A04/A18 的独立验证/验收。
- **未 push**：只在本地分支提交；未动主仓分支/worktree、未改他人 worktree。
- **无真实模型/外发/客户数据**：未调用本地模型/权重/真实外部 LLM/Embedding/Reranker API，未使用真实客户材料；所有 fixture 为人工构造虚构数据。
- **M09 运行链路未接入**：`pin_for_run`/`resolve_for_run` 已提供并通过 API 级在途固定测试，但 M09 runtime 尚未实现/接入（S02 当前范围外）；实际运行是否调用该端口待后续模块集成验证。
- **无 HTTP/OpenAPI 路由层**：M04 的 service/持久化 API 已实现，但未新增 FastAPI 路由（本工作包未要求，接口层后续工作包）。
- **审计事件**：未把发布动作写入 M01 `audit_event`（本包未要求；安全停用实时性通过状态读取+活检验证）。可作为后续跨模块增强。
- **灰度基准判定输入**：`report_baseline_result(passed)` 由调用方提供，不包含真实评测服务自动采样/指标计算；流量分桶为确定性哈希，不含真实流量权重/限流联调。
- **Redis 信号**：为 PG 权威之上的 best-effort 派生通知；集成测试验证了 `SADD` 成员与 PG 实时 REVOKED，未做多实例 pub/sub 消费端压测；Redis 不可用不影响撤权正确性（`last_signal_error` 记录错误类别）。
- **并发/性能**：真实并发仅覆盖两线程发布 CAS/完成灰度 CAS 等关键场景；未做高并发压力、长事务/死锁/容量测试。PG 装载为租户级 `FOR UPDATE`，大数据量下性能需后续评估。
- **迁移**：在隔离 PG 16.14 上验证 upgrade/downgrade/再 upgrade；未做生产窗口/备份恢复演练（无生产授权）。
- **既有单测的集成环境变量冲突**：见第 6 节失败观察；非本次代码缺陷，但在 CI/后续联合跑时应注意不要把 `INDUSTRIAL_DATABASE_URL` 混入离线 unit 运行。

## 8. 自检结论

- 实现完整度（工程自检）：ConfigRevision/schema、全依赖固定、审批绑定、逐 Agent 灰度/影响分析、在途固定、实时停用/活检、受保护覆盖拒绝、PG 持久化 + Redis 信号、迁移 0006 均已真实代码实现并有对应测试；无生产 mock/空壳替代（内存实现用于离线单测；集成轨使用真实 PG/Redis）。
- 自检命令：unit 562 passed、contract 75 passed、security 86 passed、integration 104 passed；ruff/mypy/check_comments/check_architecture/check_secrets/validate_starter 全部退出 0。
- **自检通过 ≠ PASS / 验收**：WP-018 / STEP-035 的最终验证（STEP-036）与验收由 A16/A04/A18 决定；本回执不宣称 `PASS`。
