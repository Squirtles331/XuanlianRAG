# DS-0043｜STEP-036 WP-018 联合发布与配置·独立验证证据

- 执行者：A16 自动化测试智能体·DS
- 验证时间：2026-12-26（UTC+08:00）
- 被验 commit：`0103c1dc2eb61fd4e2ebdb5ab7aef9e930871201`
  （`feat/ds-DS-0042-step-035-wp-018-impl`，父 `ddfbd302e7ca47c2d86e06ae77f1b0783fbe7209`；
  基线 `origin/master = ddfbd302...`，`git merge-base --is-ancestor origin/master HEAD` = 0）
- 验证分支：`feat/ds-DS-0043-step-036-wp-018-verify`（自 `0103c1dc` 新建，仅本地提交，**未 push**）
- worktree：`workspace/ds/A16-automation-qa/worktrees/DS-0043`
- 结论先行：**STEP-036 WP-018 六个工程必需 Case 独立验证 PASS（工程验证通过）**；
  未发现阻断性缺陷，无 FAIL / BLOCKED / SKIPPED 的 Case。最终 `PASS/ENGINEERING_PASS` 与
  LEDGER 回填由 A01/A04 按流程裁定；本证据不写 `execution/LEDGER.json`、不写 HANDOFF。

## 0. 一句话结论

| Case | 轨 | 本轮判定 | 独立证据（本分支新增测试） |
|---|---|---|---|
| TC-018-POS | OFFLINE | **PASS** | `tests/unit/test_wp018_verify_core.py` 3 例（config 全链、全类别传递闭包、暂停/回滚/固定链） |
| TC-018-NEG | OFFLINE | **PASS** | `tests/unit/test_wp018_verify_core.py` 12 例（缺失/环/不兼容/审批/陈旧 CAS/撤销不可复活/在途固定/活检/灰度反例） |
| TC-018-INTEGRATION-1 | INTEGRATION | **PASS** | `tests/integration/test_wp018_verify_integration.py` 11 例（真实 PG `ds0043_wp018` + 真实 Redis db10） |
| TC-018-SECURITY-2 | SECURITY | **PASS** | `tests/security/test_wp018_verify_security.py` 7 例（含真实 M01 `AclEvaluator` 活检） |
| M04-FUNC | CONTRACT | **PASS** | `tests/contract/test_wp018_verify_contract.py` 7 例（状态机/闭包/灰度与影响分析/回滚/TypedError/实时停用） |
| M04-EDGE | SECURITY | **PASS** | `tests/security/test_wp018_verify_security.py` 7 例（缺失/循环/不兼容/撤销/过期/在途/共享升级） |

- 独立验证新增**测试 47 例**：unit 15 + contract 7 + security 14（其中 M04-EDGE 7 例）+ integration 11。
- 全量门禁最终（含本轮新增）：unit **577 passed**、contract **82 passed**、
  security **100 passed**、integration **115 passed**；四轨 **0 failed / 0 skipped**，退出码均 0。
- 静态门禁全过：ruff、mypy(54 files)、check_comments、check_architecture、check_secrets、
  `validate_starter.py --self-test`、`git diff --check`；冻结路径 staged diff 为空。
- **A13 自测未被采信为本轮结论**：本轮重新跑全量基线（unit 562 / contract 75 /
  security 86 / integration 104）后，再以 A16 自写的 47 例与全量门禁为证据。
- **未改** A13 实现代码、迁移、A13 测试、specs、execution、PACKAGE_MANIFEST.sha256、
  pyproject/uv.lock/tests/conftest.py。

## 1. 被验对象 / 基线与范围核对

| 核对项 | 实际值 |
|---|---|
| `git fetch origin` 后 `origin/master` | `ddfbd302e7ca47c2d86e06ae77f1b0783fbe7209` |
| 被验 commit | `0103c1dc2eb61fd4e2ebdb5ab7aef9e930871201`（`git cat-file -t` = commit；本地对象，非 origin 分支） |
| 被验 commit 父 | `ddfbd302e7ca47c2d86e06ae77f1b0783fbe7209` |
| 被验 commit 规模 | `git show --stat 0103c1dc`：14 files changed, 7096 insertions(+), 258 deletions(-)（A13 交付） |
| 验证 worktree 起点 HEAD | `0103c1dc...`（`git worktree add -b feat/ds-DS-0043-step-036-wp-018-verify <wt> 0103c1dc`） |
| 工作区初始状态 | clean（0 既有改动） |
| 本轮改动范围 | **仅新增** `tests/unit/test_wp018_verify_core.py`、`tests/unit/_wp018_verify_support.py`、`tests/contract/test_wp018_verify_contract.py`、`tests/security/test_wp018_verify_security.py`、`tests/integration/test_wp018_verify_integration.py`、`evidence/step-036-wp-018-verification.md` |
| 未改 | A13 全部实现/迁移/测试、冻结规格/执行图/CASE、LEDGER、PACKAGE_MANIFEST、锁文件、conftest |
| 主仓 | 未切分支、未改工作区（仅 `git fetch origin` 只读更新远端引用） |

## 2. 开工前读取的冻结输入（只读）

- `AGENTS.md`、`execution/EXECUTION_RULES.md`、`execution/EXECUTION_GRAPH.json` STEP-036
  （VERIFY，cases：TC-018-POS/NEG/INTEGRATION-1/SECURITY-2、M04-FUNC×2、M04-EDGE×2）
- `execution/TEST_CASES.json` 上述 6 个 Case 原文（均 `engineering_required=true`，无 MODEL 轨）
- `execution/phases/S02.md` WP-018（STEP-035 实施 / STEP-036 验证、验收标准、Case 表）
- `specs/modules/M04_配置与发布.md`（M04-R01/R02 全文）
- `specs/contracts/05_MODEL_SECURITY_RELEASE.md`（联合发布语义）
- A13 证据 `evidence/step-035-wp-018-implementation.md`、新代码
  `src/industrial_ai/platform/releases/**`、迁移 `0006_*.py`、A13 测试文件；
  既有 `tests/unit/test_releases.py`（14 例）
- `execution/REQUIREMENTS.json` 中 M04-R01/R02、R-018 条目

## 3. 独立验证方法与独立性说明

1. **不采信 A13 自述**：先用基线 `0103c1dc` 复跑全量四轨（见第 5 节），
   确认基线计数后再编写本轮验证测试。
2. **期望值来自冻结规格**：所有测试以 M04-R01/R02、specs/contracts/05 与
   TEST_CASES 的原文要求为断言依据；使用 A16 自取的租户 UUID、资源键/版本、
   配置值与固定时刻（`VERIFY_NOW = 2027-01-15T09:30Z`、独立审批人 UUID），
   未复制 A13 的断言或私有 helper。
3. **独立测试命名以 Case ID 开头**：每个测试函数 docstring 均以对应
   `TC-018-*` / `M04-*` 开头；测试函数按 Case 维度分布（见第 4 节映射）。
4. **自写共享夹具**：`tests/unit/_wp018_verify_support.py`（纯内存构造/发布辅助，
   仅本轮验证使用），contract/security/integration 通过 sys.path 引用。
5. **白盒故障注入仅用于模拟不可经公开 API 产生的数据损坏**（如已发布依赖行
   被物理移除/审批后配置被篡改），在测试内明确标注；其余全部走公开 API。
6. **不使用 A13 的测试文件作本轮证据**；A13 的 14 个既有 releases 单测仍在全量
   unit 中通过，仅作回归存在性验证。

## 4. 六 Case 逐项判定与断言映射

### 4.1 TC-018-POS（OFFLINE）→ PASS（3 例）

| 独立验证测试 | 覆盖的冻结要求 | 关键断言（摘） |
|---|---|---|
| `test_tc018_pos_config_revision_schema_validate_approve_publish_resolve` | config schema 正向全链：revision→验证→审批→发布→解析、白名单局部覆盖 | DRAFT row_version=1 → VALIDATED=2 → APPROVED=3 → PUBLISHED=4；schema_id/version/digest 绑定；`approved_digest==content_digest==compute_digest()`；`resolve_config` 返回同一 revision；白名单覆盖只改副本不改基线 |
| `test_tc018_pos_transitive_closure_pins_all_release_categories` | 发布解析全部传递依赖、hash、匹配 schema 与能力并固定 | 8 类固定依赖（agent_revision、evaluation_profile、knowledge_generation、strategy、tool、node_executor、prompt_revision、model_profile）全部进入闭包；每项 version+manifest_id+64 位 content_digest 与目标一致；闭包稳定排序；`closure_digest==closure_digest(pinned_closure)`；`resolve_active` 重解析通过 |
| `test_tc018_pos_pause_resume_rollback_and_inflight_pin_chain` | 暂停/恢复、逐 Agent 绑定、在途固定、回滚、撤销 | SUSPENDED→解析 VERSION_CONFLICT；resume 后恢复；pin v2 后 suspend 使固定解析 VERSION_CONFLICT；回滚 v2→v1（row_version 2→3）且固定 run 仍 v2；撤销 v2 后固定解析 REVOKED、active 仍在 v1 |

### 4.2 TC-018-NEG（OFFLINE）→ PASS（12 例）

| 独立验证测试 | 反例/故障点 | 关键断言（摘） |
|---|---|---|
| `test_tc018_neg_missing_references_refused_without_partial_write` | missing refs | 缺失直接依赖、传输缺失（白盒移除叶子）、未注册 schema、未知清单 ID；`VERSION_CONFLICT`/`MODEL_SCHEMA_INVALID`；失败后仍 DRAFT、pinned_closure 空、无绑定；correlation_id 透传 |
| `test_tc018_neg_dependency_cycles_self_two_and_three_node_refused` | 循环依赖 | 自环/两节点/三节点环→`VERSION_CONFLICT` 且含“循环”；不写闭包/绑定 |
| `test_tc018_neg_incompatible_major_schema_capability_refused` | 不兼容 | 主版本、required_schema、required_capabilities、清单级 required_capabilities、expected_major 五项逐一拒绝；匹配约束正向对照通过 |
| `test_tc018_neg_unvalidated_expired_and_digest_drifted_approval_refused` | 审批 | 未验证不能审批/发布；过期（过去/等时边界/30s 后）→`APPROVAL_REQUIRED`；父 config 漂移与依赖闭包漂移（依赖摘要被改）均拒绝且无绑定 |
| `test_tc018_neg_stale_cas_fence_never_overwrites_any_binding` | 并发 CAS（串行陈旧 fence） | 发布/回滚/Agent opt-in/rollback_agent 携过期 row_version→`STALE_FENCE`；失败不改绑定/状态/行版本；正确 fence 才切换 |
| `test_tc018_neg_rollout_cas_and_observation_gate_refuse_premature_switch` | 灰度观察期/CAS | 观察期未满→`VERSION_CONFLICT`；灰度 fence 过期→`STALE_FENCE`；失败后 Agent 绑定与状态不变；期满正确 fence 唯一一次切换；COMPLETED 不可重复 complete |
| `test_tc018_neg_revoked_manifest_cannot_be_resurrected` | 撤销复用 | save 同版本/`resume`/`rollback`/`rollback_agent`/`opt_in_agent`/`start_rollout`/`resolve_active` 全部拒绝（VERSION_CONFLICT/REVOKED）；撤销幂等；合法回滚 v1 不复活 v2 |
| `test_tc018_neg_revoked_config_revision_cannot_be_resurrected` | 配置撤销复用 | 撤销后 resolve_config→REVOKED；resume/rollback→REVOKED；同 revision 重登记→VERSION_CONFLICT |
| `test_tc018_neg_config_revision_unvalidated_expired_and_stale_fence` | 配置审批/有效期/CAS | 未验证审批、未审批发布、过期发布、陈旧 fence 全部拒绝；正确 fence 后 config_binding 切换且 row_version 递增；回滚带陈旧 fence 拒绝 |
| `test_tc018_neg_inflight_pin_never_drifts_but_revocation_wins` | 在途固定版本 | 共享升级/100% 灰度完成/重复 pin 均不使旧 run 漂移（幂等返回 v1）；新 run 固定 v2；v1 撤销后旧 run REVOKED、v2 run 可用 |
| `test_tc018_neg_permission_probe_is_live_fail_closed_and_propagates_domain` | 权限活检 | 每次解析调用探针；False→ACL_DENIED（5 个入口逐一）；探针普通异常→ACL_DENIED fail-closed；DomainError(REVOKED) 原样传播；拒绝时清单仍 PUBLISHED；恢复允许后成功 |
| `test_tc018_neg_rollout_requires_subscription_explicit_fields_and_observation` | 灰度参数/订阅 | 流量 0/101/True、观察期 0/False、空白 baseline/rollback、空白 agent→`MODEL_SCHEMA_INVALID`；未订阅/同候选/重复灰度→`VERSION_CONFLICT`；灰度中改绑/回滚拒绝；基准失败→AUTO_STOPPED 且回到 v2（不恢复失效版本） |

### 4.3 TC-018-INTEGRATION-1（INTEGRATION，真实 PG+Redis）→ PASS（11 例）

环境：**真实 PostgreSQL 16.14**，独占新建库 `ds0043_wp018`（alembic `0006 (head)`）；
**真实 Redis 5.0.14.1**，独占 db10。每个用例使用全新 `uuid4` 租户；不清共享库/他人 db。
迁移与连接指向均由 `INDUSTRIAL_TEST_PG_URL` / `INDUSTRIAL_TEST_REDIS_URL` /
`INDUSTRIAL_DATABASE_URL` 显式指定（值见第 5 节）。

| 独立验证测试 | 覆盖要求 | 关键断言（摘） |
|---|---|---|
| `test_tc018_integration_1_real_pg_and_redis_environment_fingerprint` | 真实轨证据（非其他轨代替） | 方言=postgresql；`current_database()=ds0043_wp018`；alembic=0006；六张新表与 manifest 8 列存在；Redis PING 成功且连接 db=10 |
| `test_tc018_integration_1_pg_config_revision_lifecycle_and_revoke_realtime` | config revision 真实持久化 + 撤销实时 | 发布跨新 PgReleaseService 实例可解析；回查 config_revision/config_binding 原始行；撤销后新实例立即 REVOKED，行 state=revoked |
| `test_tc018_integration_1_pg_concurrent_publish_cas_only_one_winner` | **真实两线程/两连接并发 CAS** | 两独立引擎带 `expected_row_version=1` 同时发布 v2/v3：恰 1 成功、1 `STALE_FENCE`；最终 active_binding row_version=2 只指向胜者；败者仍 APPROVED；之后旧 fence 再发布仍 STALE_FENCE |
| `test_tc018_integration_1_pg_concurrent_config_and_agent_binding_cas` | 真实并发 CAS（config/agent binding） | 两份已审批 revision 同携 expected=0 并发 `publish_config_revision`：仅一份成功；config_binding row_version=1 指向胜者；同一 Agent 两版本并发 `opt_in_agent`：仅一份成功（另一 STALE_FENCE），agent_binding row_version=1 |
| `test_tc018_integration_1_pg_missing_refs_refused_and_no_partial_write` | missing refs（真实 PG） | 缺失依赖/未注册 schema/循环依赖拒绝；失败后数据库原始行仍 draft、row_version=1、pinned_closure 空、无 active_binding |
| `test_tc018_integration_1_pg_revoked_version_not_reused_or_resurrected` | 撤销复用（真实 PG） | save 同版本/rollback/resume/opt_in_agent/rollback_agent/resolve_active 全部拒绝；DB state=revoked；合法回滚 v1 后 v2 仍 revoked |
| `test_tc018_integration_1_pg_inflight_pin_fixed_across_upgrade_and_rollout` | 在途固定版本（真实 PG） | run_release_pin 落库两条；共享升级+100% 灰度完成+重复 pin 后旧 run 仍 v1、新 run 为 v2；撤销 v1 后旧 run REVOKED、新 run 可用 |
| `test_tc018_integration_1_pg_permission_biopsy_denies_pinned_run_and_agent` | 权限活检（真实 PG，跨实例） | 活检允许时固定运行可解析；新实例探针 False→三个解析入口均 ACL_DENIED、清单 DB state=published；探针异常→fail-closed ACL_DENIED；恢复后成功 |
| `test_tc018_integration_1_pg_deep_closure_persisted_and_dependency_revoke_blocks` | 全传递闭包落库 + 撤销实时 | pinned_closure JSON 含 leaf+mid 两项摘要；跨实例解析可用；撤销深层 leaf 后 resolve_active 与固定 run 均 REVOKED，父清单仍 PUBLISHED |
| `test_tc018_integration_1_redis_revocation_signal_is_derived_pg_is_authority` | 真实 Redis 派生信号 | 撤销后 Redis 集合含 manifest_id；删除该派生键后无 Redis 实例仍按 PG 实时 REVOKED（固定 run + active） |
| `test_tc018_integration_1_pg_expired_approval_refused_without_binding` | 过期审批（真实 PG） | 过期审批发布→APPROVAL_REQUIRED；DB 行仍 approved、active_binding count=0 |

### 4.4 TC-018-SECURITY-2（SECURITY）→ PASS（7 例，见 4.6 之外）

| 独立验证测试 | 覆盖要求 | 关键断言（摘） |
|---|---|---|
| `test_tc018_security_2_stale_cas_fence_never_overwrites_binding` | 并发 CAS（安全轨） | 发布/回滚携陈旧 fence→STALE_FENCE 且绑定清单/摘要/row_version 不变；正确 fence 唯一目标 |
| `test_tc018_security_2_revoked_version_cannot_be_reused_or_resurrected` | 撤销复用 | save/resume/rollback/rollback_agent/opt_in_agent/resolve_active 逐一拒绝；合法回滚不复活 v2 |
| `test_tc018_security_2_real_m01_acl_biopsy_overrides_pinned_release` | **真实 M01 AclEvaluator 权限活检** | engineer/WRITE + subject 绑定条目；策略版本 1→2 后固定 run/Agent/active 均 ACL_DENIED，清单仍 PUBLISHED；恢复策略版本后又允许 |
| `test_tc018_security_2_permission_probe_false_and_exception_fail_closed` | 权限活检 fail-closed | 每次解析调用探针；False→ACL_DENIED；普通异常→ACL_DENIED 且 retryable=False |
| `test_tc018_security_2_local_overrides_cannot_override_platform_rules` | 局部配置不得覆盖安全规则 | permissions/permission/acl/security/version*/schema*/policy_revision/data_classification/data_level/classification/budget/quota/audit*/external_api*/egress*/approval*/review_policy **逐字段** ACL_DENIED；system.*/platform.*/_* 拒绝；未声明字段拒绝；受保护字段进 schema 白名单注册时 ACL_DENIED；白名单内普通字段正向通过 |
| `test_tc018_security_2_errors_do_not_echo_config_values_or_secrets` | 错误不回显原文/secret | sentinel 原文与非法字面量不出现在 message/details/problem；字段名与 correlation_id 可诊断；仍为 MODEL_SCHEMA_INVALID |
| `test_tc018_security_2_revoked_config_revision_realtime_and_cas` | 配置安全边界 | suspend→resolve VERSION_CONFLICT；resume 恢复；revoke 后 REVOKED、resume/rollback/重复登记拒绝；配置绑定陈旧 fence 不覆盖、正确 fence 才切换 |

### 4.5 M04-FUNC（CONTRACT）→ PASS（7 例）

| 独立验证测试 | 覆盖要求 | 关键断言（摘） |
|---|---|---|
| `test_m04_func_manifest_lifecycle_atomic_binding_and_illegal_transitions` | 草稿→验证→审批→发布→暂停/恢复/撤销 | 每状态字段/row_version（1→2→3→4→5→6→7）；未发布无绑定；ActiveBinding 的 digest/row_version；非法转换错误码（VERSION_CONFLICT/APPROVAL_REQUIRED）；暂停/恢复/撤销后解析行为 |
| `test_m04_func_closure_hash_schema_capability_and_digest_sensitivity` | 全部传递依赖、hash、schema/能力匹配 | model_profile←prompt_revision←workflow 链闭包与摘要；`compute_digest` 分别对 config/dependencies/capabilities/schema_ref/pinned_closure 敏感；不匹配依赖拒发 |
| `test_m04_func_config_schema_revision_contract_and_capability_matching` | config schema/revision 合同、能力匹配 | schema_ref/digest、revision 字段/状态/行版本；schema_digest 绑定；schema 所需能力缺失→VERSION_CONFLICT；白名单覆盖返回合并新 dict |
| `test_m04_func_rollout_explicit_fields_and_independent_impact_report` | 逐 Agent 灰度 + 独立影响分析 | RolloutState 五值；ReleaseRollout 必备字段（tenant/agent/流量/观察期/基准/回滚条件/起止时间）；影响报告四类状态（already_active/unchanged_requires_opt_in/rollout_in_progress/unsubscribed_no_effect）；暂停→恢复→完成；仅 opt-in Agent 切换；跨租户分析拒绝 |
| `test_m04_func_rollback_only_switches_to_legal_published_versions` | 回滚仅合法版本 | 草稿/暂停→VERSION_CONFLICT、撤销→REVOKED、不存在→VERSION_CONFLICT；合法回滚 digest/row_version 正确；Agent 回滚与配置回滚同样仅合法；失败不改绑定 |
| `test_m04_func_typed_problem_error_contract_fields_and_correlation` | 统一 TypedError | 5 类错误逐一：DomainError 子类、冻结 ErrorCode、retryable=False、correlation_id 透传、problem 字段集恰为 code/message/retryable/details/correlation_id、details 含 correlation_id 项、无 Traceback |
| `test_m04_func_safety_stop_is_realtime_even_for_pinned_and_agent_resolution` | 安全停用实时生效（不因固定恢复） | v1 撤销后固定 run/Agent/active/opt-in/rollback 均 REVOKED；resume 拒绝；同版本不可复用 |

### 4.6 M04-EDGE（SECURITY）→ PASS（7 例，逐项独立 test 函数）

| 独立验证测试 | 逐项要求 |
|---|---|
| `test_m04_edge_missing_dependency_refused` | 缺失依赖拒发、DRAFT 无绑定、诊断含资源键+版本 |
| `test_m04_edge_cycle_dependency_refused` | 三节点循环拒发、三清单均 DRAFT 无闭包 |
| `test_m04_edge_incompatible_dependency_refused` | 主版本/schema/能力三维度分别独立捕获断言 |
| `test_m04_edge_revoked_dependency_refused_at_validate_publish_and_resolve` | 验证前/审批后/已发布后的撤销分别在 validate/publish/resolve（含固定 run）拒发 |
| `test_m04_edge_expired_approval_and_digest_drift_refused` | 未验证不可审批/发布；过期（含等时边界）与审批后 digest 漂移拒发 |
| `test_m04_edge_inflight_old_version_does_not_drift` | 在途旧版本不随共享升级/灰度扩量/改绑漂移；重复 pin 幂等 |
| `test_m04_edge_shared_upgrade_does_not_affect_unsubscribed_agents` | 共享升级不改未 opt-in 的 A/B；未订阅 Agent 解析拒绝且影响结论 unsubscribed_no_effect |

## 5. 全量门禁结果表（含本轮新增测试）

运行环境：Windows；Python 3.14.5；uv 0.11.20；PostgreSQL 16.14；Redis 5.0.14.1。
集成隔离参数（仅 integration 轨设置）：
`INDUSTRIAL_TEST_PG_URL=postgresql+psycopg://postgres@localhost:5432/ds0043_wp018`、
`INDUSTRIAL_TEST_REDIS_URL=redis://localhost:6379/10`、
`INDUSTRIAL_DATABASE_URL=postgresql+psycopg://postgres@localhost:5432/ds0043_wp018`。
unit/contract/security 轨**不设置**任何 `INDUSTRIAL_*` 环境变量。

| # | 命令 | passed | failed | skipped | exit |
|---|---|---:|---:|---:|---:|
| 1 | `uv run pytest tests/unit -q` | 577 | 0 | 0 | 0 |
| 2 | `uv run pytest tests/contract -q` | 82 | 0 | 0 | 0 |
| 3 | `uv run pytest tests/security -q` | 100 | 0 | 0 | 0 |
| 4 | `uv run pytest tests/integration -q -m integration`（隔离 PG + Redis） | 115 | 0 | 0 | 0 |
| 5 | `uv run ruff check src tests tools migrations` | — | — | — | 0（All checks passed!） |
| 6 | `uv run mypy` | — | — | — | 0（Success: no issues found in 54 source files） |
| 7 | `uv run python tools/check_comments.py` | — | — | — | 0（PASS） |
| 8 | `uv run python tools/check_architecture.py` | — | — | — | 0（PASS） |
| 9 | `uv run python tools/check_secrets.py` | — | — | — | 0（PASS） |
| 10 | `uv run python tools/validate_starter.py --self-test` | — | — | — | 0（Negative fixture checks: 4；Static package PASS \| modules=27 \| phases=13 \| work_packages=78 \| steps=156 \| requirements=150 \| cases=368 \| gates=17） |
| 11 | `git diff --check` | — | — | — | 0 |
| 12 | `git diff --cached --name-only -- specs execution PACKAGE_MANIFEST.sha256` | — | — | — | 0 且输出为空 |

- 四轨计数相对基线增量：unit +15（562→577）、contract +7（75→82）、
  security +14（86→100）、integration +11（104→115）。
- 原始输出日志：`workspace/ds/A16-automation-qa/deliverables/DS-0043/logs/01-unit.log`
  … `11-git-diff-check.log`（本轮生成）。
- 基线复跑（新增测试前，同一 worktree `0103c1dc`）：unit 562、contract 75、
  security 86、integration 104 全部 passed/exit 0；与 A13 自述一致后开始独立编写测试。

### 5.1 环境观测（非隐藏）

- 首次运行 integration 全量时**未设置** `INDUSTRIAL_DATABASE_URL`，既有
  `tests/integration/test_pg_persistence.py::test_pg_migration_upgrade_downgrade_upgrade`
  失败：`migrations/env.py` 经 `load_settings()` 取到 test 默认 sqlite URL，
  SQLite 不支持迁移中的 `char_length` 约束（`sqlite3.OperationalError: no such
  function: char_length`），103 passed / 1 failed。设置
  `INDUSTRIAL_DATABASE_URL=.../ds0043_wp018` 后 104 passed（本轮最终 115 passed）。
  这是既有迁移测试对 alembic 环境变量的依赖，不是本轮实现/测试的失败；已在
  门禁环境参数中显式设置。unit 轨仍严格不带该变量，避免 `test_settings` 既有断言失败。
- Redis db10 运行前仅有 3 个默认 celery/kombu 键；既有
  `tests/integration/test_redis_broker.py` 的 `flushdb()` 会清空其测试库（这是该
  既有套件既有行为）。未触碰其他 Redis db；本轮撤销信号键使用独立租户 UUID。

## 6. 发现的问题 / 观察（交 A01 裁定）

**阻断性缺陷：未发现（0 个）**；六个 Case 无 FAIL/BLOCKER。以下为非阻断观察，
不是本轮 Case 的判定依据，未自行修复，建议 A01 评估是否立项：

| 编号 | 观察 | 最小复现 | 级别建议 |
|---|---|---|---|
| O-036-01 | `validate(..., schema=S)` 未校验 `manifest.schema_ref == S.schema_ref()`；声明 `schema_ref="other@1"` 的清单可用另一已注册 schema 验证并发布（依赖方的 `required_schema` 只比对该声明字符串） | 注册 `ConfigSchema(schema_id="cfg",version="1")`；`ReleaseManifest(..., schema_ref="other@1", config={...合法...})`；`service.validate(id, schema=cfg)` → 成功 VALIDATED；随后可 approve/publish | 合同澄清/低（schema 绑定自洽性） |
| O-036-02 | `opt_in_agent(tenant, "", ...)` 因 `AgentBinding.agent_key` pydantic 约束抛裸 `ValidationError`，不是带 `ErrorCode`/`correlation_id` 的 `ReleaseError`（`start_rollout` 对空 agent_key 已正确返回 `MODEL_SCHEMA_INVALID`） | 发布 v1 后 `service.opt_in_agent(T, "", "workflow", key, v1.manifest_id)` → `pydantic.ValidationError` | 低（公共 API 非法入参的错误类型不一致） |
| O-036-03 | 受保护局部覆盖只按**顶层字段名**判断：schema 白名单若写 `custom.budget`（非 `budget` 根）可通过注册与覆盖校验（顶层 `budget`/`permissions`/… 均正确拒绝） | `ConfigSchema(schema_id="cfg2",version="1",fields={"custom.budget":ConfigFieldSpec(type="integer")},overridable_fields=("custom.budget",))` → 注册成功，`validate_local_overrides(..., {"custom.budget":999999})` 返回通过 | 低（纵深防御/命名约定） |

补充设计口径（非缺陷）：回滚只要求目标是仍 PUBLISHED 且实时合法的版本，不重新
校验历史审批是否已过有效期（审批有效期用于发布门槛）；在途 pin 不漂移但
REVOKED/SUSPENDED/依赖撤销/权限活检始终优先，均符合 M04-R01/R02 的明文要求。

## 7. 未验证边界 / 不宣称

- 不宣称最终 `PASS`/`ENGINEERING_PASS`/验收：本证据是 A16 独立验证结果，最终
  状态与 LEDGER/HANDOFF 由 A01/A04 按流程回填；**未改** `execution/**`、`specs/**`。
- 未调用真实模型/外部付费 API/真实客户数据；全部 fixture 为 A16 虚构。
  本验证只覆盖 TC-018 的 OFFLINE/CONTRACT/SECURITY/INTEGRATION 工程轨，
  不证明真实容器、真实模型、真实客户或实际审批签核。
- 并发仅覆盖两线程/两连接的关键 CAS（清单发布、配置发布、Agent opt-in）；
  未做高并发/长时间压力/死锁/容量/性能测试。
- 真实 PG 版本 16.14、Redis 5.0.14.1 的本地实例；未做生产迁移窗口/备份恢复演练。
- Redis 撤销信号只验证 `SADD` 成员与 PG 权威；未验证多实例 pub/sub 消费端/压测；
  Redis 不可用场景仅从“派生信号被删除后 PG 仍实时拒绝”这一角度验证。
- 未验证 HTTP/OpenAPI 路由层（本包未提供）、M01 `audit_event` 写入（A13 自述未做）、
  M09 runtime 实际接入 `pin_for_run`/`resolve_for_run`（M09 尚未实现）、
  model /provider drift 记录（05 合同，属后续集成）。
- 灰度流量分桶只验证确定性与阈值行为；未接真实流量权重/限流联调。

## 8. 复现（本 worktree，`0103c1dc` + 本轮验证提交）

```powershell
# offline / contract / security（不设置任何 INDUSTRIAL_* 环境变量）
uv run pytest tests/unit -q
uv run pytest tests/contract -q
uv run pytest tests/security -q

# integration（独占隔离库 ds0043_wp018 + Redis db10；先 alembic upgrade head）
$env:INDUSTRIAL_TEST_PG_URL='postgresql+psycopg://postgres@localhost:5432/ds0043_wp018'
$env:INDUSTRIAL_TEST_REDIS_URL='redis://localhost:6379/10'
$env:INDUSTRIAL_DATABASE_URL='postgresql+psycopg://postgres@localhost:5432/ds0043_wp018'
uv run pytest tests/integration -q -m integration

uv run ruff check src tests tools migrations
uv run mypy
uv run python tools/check_comments.py
uv run python tools/check_architecture.py
uv run python tools/check_secrets.py
uv run python tools/validate_starter.py --self-test
git diff --check
```

## 9. 本轮改动文件（全部为本轮独立验证新增）

| 文件 | 说明 |
|---|---|
| `tests/unit/test_wp018_verify_core.py` | 新增 15 例：TC-018-POS（3）+ TC-018-NEG（12） |
| `tests/unit/_wp018_verify_support.py` | A16 自写独立验证共享夹具（非测试） |
| `tests/contract/test_wp018_verify_contract.py` | 新增 7 例：M04-FUNC |
| `tests/security/test_wp018_verify_security.py` | 新增 14 例：M04-EDGE（7）+ TC-018-SECURITY-2（7） |
| `tests/integration/test_wp018_verify_integration.py` | 新增 11 例：TC-018-INTEGRATION-1（真实 PG+Redis） |
| `evidence/step-036-wp-018-verification.md` | 本证据 |

本验证提交：`feat/ds-DS-0043-step-036-wp-018-verify` 分支 HEAD（仅本地 commit，
未 push；提交 SHA 见回执 `DS-0043-A16-verification-receipt.md`）。
