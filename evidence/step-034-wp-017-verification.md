# DS-0034｜STEP-034 WP-017 Embedding 及 Reranker 独立验证

- 执行者：A16·DS 自动化测试（A02·DS 项目管理派发，依 A01·DS DS-0032 指令）
- 派发时间：2026-12-25；验证执行时间：2026-12-26 00:05–00:30（UTC+08:00）
- 被验对象：分支 `feat/ds-DS-0031-step-033-wp-017-impl` @ `3ab035e6b9e3521a30ae2b55fd14e0011936d919`（STEP-033 WP-017 实施）
- 基线：`integration/ds-S02` @ `60f3f218c567df5bb57b86d718156da7e8e76682`

## 0. 结论先行

- **建议 STEP-034 state = ENGINEERING_FAIL**（非 PASS、非 BLOCKED）：5 个工程必需 Case 中
  **TC-017-INTEGRATION-2 与 M03-EDGE 各有 1 条独立验证断言失败**（缺陷 D-034-01、D-034-02），
  失败断言行已按派单要求原样保留，未修改 `src/**`、A09 测试、迁移、冻结文件。
- **TC-017-MODEL-1 = BLOCKED**（IN02 `NOT_PROVIDED`，无获批真实 Embedding/Reranker provider）：
  全程未发起真实外网/付费调用，未伪造真实 provider 证据，**不宣称 MODEL 轨 PASS 或整体 VERIFIED**。
- 独立新增 4 个测试文件 + 1 个 helper：**200 个参数化测试项**（unit 146、contract 25、security 18、
  integration 11）；最终 **198 passed / 2 failed / 0 skipped**。其它已验部分（协议适配、向量空间
  meta、维数/批量/重排校验、同空间回退与跨空间拒绝、RRF 受控降级、唯一映射、审计脱敏、
  price_revision 发送前 fail-closed 等）验证通过，详见 §3/§4。
- 缺陷摘要：
  1. **D-034-01（M03-EDGE / M03-R02，并发配额扣减不一致）**：`_invoke_once` 的 `finally` 无条件
     调用 `quota_release`；当 `quota_acquire` 因并发上限已满而拒绝（QUOTA_EXCEEDED）时，也会
     释放**外层在途调用**的并发槽位，导致随后第三个调用在配额上限=1 且外层仍在途时被放行。
     该 `finally` 结构为 60f3f218 基线既有（WP-016 遗留），但在本 WP 的工程必需 M03-EDGE
     「并发配额扣减一致」下被独立验证暴露 → M03-EDGE FAIL。缺陷不在 WP-017 新增代码内，但阻断
     本 WP 工程必需 Case 通过。
  2. **D-034-02（TC-017-INTEGRATION-2 / 费用可追·price_revision 精确匹配）**：画像钉住
     `price_revision=1` 且注册表同时存在 rev2(0.004) 时，网关检查/响应成本/结算回执都用 rev1
     （正确），但 **M02 的 `budget_reservation` 行按 `current()` 最新 rev2 预占**：
     `reserved_minor=400`、`price_revision=2`（应为 rev1 的 200 / 1）。预占与回执的价格版本不一致，
     费用可追性被破坏；若钉住的是更贵旧版而新版更便宜，预占可能低估、实际结算被 REJECTED。
     缺口在 `StandardGovernancePort._reserve`（未传画像 price_revision）与 M02 `reserve` 使用
     `current()` 的组合（WP-017 新增的 check_budget/settle 已钉住 rev，但预占未钉住）。
     2026-12-26 真实 PG 复核行见 §5.D。
- 复验≠验收；最终结论由 A04·发布验收给出。

## 1. 工作副本、分支、提交与环境

| 项 | 值 |
|---|---|
| 只读主仓 | `D:\Project\ai企业知识库问答-implementation`（未在本任务 merge/push/动 master/integration；主仓 HEAD 仍 f947967 其它分支） |
| 自建 worktree | `C:\Users\s\Doubao\chats\2026-12-22\new-chat\enterprise-agent-team\workspace\ds\A16-automation-qa\worktrees\DS-0034` |
| 自建分支 | `feat/ds-DS-0034-step-034-wp-017-verify`（自 `3ab035e6…` 拉出；worktree 创建前该分支/目录不存在） |
| 被测基线 commit | `3ab035e6b9e3521a30ae2b55fd14e0011936d919`（=父 fe4ec643 + 证据 docs；父 fe4ec643 基 60f3f218） |
| 本验证提交 | 分支 HEAD（测试 + 本证据；回传 A02 的完整 SHA 即该提交） |
| Python / uv | Python 3.14.5；uv 0.11.20；`uv sync --frozen` 成功（未新增依赖、未改 uv.lock） |
| PostgreSQL | PostgreSQL 16.14，`localhost:5432` 可达 |
| 隔离库 | **`s01_migration_test_ds0034`**（本任务新建，初始 0 表；`alembic heads`=`0005 (head)` 单 head；`alembic upgrade head` 实跑 0001→0005 成功；`alembic current`=`0005 (head)`；public 表 24）；未触碰 `s01_migration_test` 与任何他人隔离库 |
| Redis 隔离 | 选用**实测空库 db1**（执行前 `DBSIZE=0`；db2–db11 同为 0，未用 A09 的 /12 或 /13–/15）。集成轨全部执行后 db1 `DBSIZE=3`（键 `celery`、`_kombu.binding_permanent.celery`、`_kombu.binding.celery`，由既有集成测试应用写入本任务隔离库）；未清理/未触碰他人 db |
| 执行环境 | 统一 `UV_NO_SYNC=1`、`PYTHONUTF8=1`；unit/security/contract 未设 PG/Redis 变量（离线）；alembic/integration 设 `INDUSTRIAL_DATABASE_URL`=`INDUSTRIAL_TEST_PG_URL`=`postgresql+psycopg://postgres@localhost:5432/s01_migration_test_ds0034`、`INDUSTRIAL_TEST_REDIS_URL=redis://localhost:6379/1` |

## 2. 改动清单（仅新增，本任务分支）

| 路径 | 类型 | 说明 |
|---|---|---|
| `tests/unit/_wp017_verify_support.py` | 新 helper | 独立验证栈：虚拟时钟、治理端口记录器、独立画像/价格构造（**不复用 A09 自测 harness**） |
| `tests/unit/test_wp017_verify_core.py` | 新测试 | TC-017-POS / TC-017-NEG（OFFLINE）：41 个测试函数 → **146 项** |
| `tests/contract/test_wp017_verify_contract.py` | 新测试 | M03-FUNC（CONTRACT）：15 个测试函数 → **25 项** |
| `tests/security/test_wp017_verify_security.py` | 新测试 | M03-EDGE（SECURITY）：10 个测试函数 → **18 项**（含 1 条保留失败断言） |
| `tests/integration/test_wp017_verify_integration.py` | 新测试 | TC-017-INTEGRATION-2（INTEGRATION）：11 个测试函数 → **11 项**（含 1 条保留失败断言） |
| `evidence/step-034-wp-017-verification.md` | 新证据 | 本文件 |

未修改任何 `src/**`、A09 原有 4 个 WP-017 测试或其它既有测试、`migrations/**`、`tests/conftest.py`、
`pyproject.toml`、`uv.lock`、`specs/**`、`execution/**`（LEDGER/HANDOFF/TEST_CASES 等）、
`PACKAGE_MANIFEST.sha256`。冻结/锁/迁移核对见 §4.4。

## 3. Case ↔ 独立测试映射（期望值取自冻结规格）

### 3.1 TC-017-POS（OFFLINE，工程必需）→ 建议 PASS（offline 控制分支）

| 检查点（冻结口径） | 独立测试（`tests/unit/test_wp017_verify_core.py`） |
|---|---|
| 两类外部 API 正向、端点 `/embeddings` `/rerank`、model 由画像注入（external_model_id 优先） | `test_tc017_pos_embedding_meta_observed_revision_model_injection`、`test_tc017_pos_reranker_top_n_order_alias_and_external_model` |
| 向量空间 meta 回传（space/dimensions/metric/profile_id/profile_revision/model_revision/observed_provider_revision） | 同上 + contract `test_m03_func_embedding_space_meta_observed_revision_and_frozen_contract` |
| 批量顺序按 index 全排列恢复、计数 batch_size、usage/cost | `test_tc017_pos_embedding_batch_permutation_restores_input_order`、`test_tc017_pos_embedding_batch_limit_precedence_and_exact_limit` |
| 单条无 index 兼容（仅单条） | `test_tc017_pos_embedding_single_response_without_index_is_accepted` |
| 请求合法可选参数 dimensions/encoding_format 透传、白名单过滤 | `test_tc017_pos_embedding_request_dimensions_and_encoding_forwarded` |
| 重排 top_n 结果数/顺序/别名 `relevance_score`；无 top_n=doc_count | `test_tc017_pos_reranker_top_n_order_alias_and_external_model`、`test_tc017_pos_reranker_without_top_n_returns_all_documents` |
| 同空间回退成功 + vector_space 审计 + 画像 meta 来源正确 | `test_tc017_pos_route_policy_embedding_space_triple_key`、`test_tc017_pos_same_space_fallback_succeeds_and_audits_vector_space` |
| usage 缺失/非法 → 保守上界 estimated 不假 0；CJK/ASCII 上界；provider 键优先级、output=0 | `test_tc017_pos_embedding_usage_missing_or_invalid_estimated_not_zero`、`test_tc017_pos_embedding_cjk_estimate_upper_bound_differs_from_ascii`、`test_tc017_pos_embedding_provider_usage_keys_and_output_zero` |
| price_revision 精确计费（网关响应口径，钉住 rev1 不被 rev2 替换） | `test_tc017_pos_price_revision_pinned_uses_profile_revision_not_latest` |
| 5xx 有限重试只结一次 + attempt 记录；可选重排成功来源 | `test_tc017_pos_retry_5xx_records_attempt_and_settles_once`、`test_tc017_pos_rerank_optional_success_sourced_from_reranker` |
| 可选重排失败 → RRF 降级显式标记（source/score_source/response=None/degraded） | `test_tc017_pos_rerank_optional_degrades_to_existing_rrf_marked` |
| 外部 API 失败/无同空间候选时绝不本地模型或跨空间替代 | `test_tc017_pos_route_policy_embedding_space_triple_key`、`test_tc017_neg_primary_failure_without_same_space_peer_does_not_substitute` |

### 3.2 TC-017-NEG（OFFLINE，工程必需）→ 建议 PASS（offline 控制分支）

| 检查点 | 独立测试（`tests/unit/test_wp017_verify_core.py`，除非另注） |
|---|---|
| Embedding 输出维度=profile.embedding_dimensions；空/NaN/Inf/bool/非数值/缺 embedding/非列表 逐例拒绝 | `test_tc017_neg_embedding_response_dimension_and_finite_matrix`（10 参数例）、`test_tc017_neg_embedding_response_bad_item_structure_rejected`（2 例） |
| 条数不符/ data 缺失/空/非列表 / index 缺失(批量)/重复/越界/负数/float/bool/str | `test_tc017_neg_embedding_response_count_and_index_matrix`（10 例）、`test_tc017_neg_embedding_response_missing_or_empty_data_rejected`（3 例） |
| 发送前请求形态：缺/空/非字符串 input 等（9 例）；批量超限 DOC_LIMIT（batch_limit ?? max_batch_size 两条路径）；dimensions/encoding_format 非法（4 例） | `test_tc017_neg_embedding_bad_request_shape_rejected_pre_send`、`test_tc017_neg_embedding_batch_over_limit_rejected_pre_send`、`test_tc017_neg_embedding_request_dimensions_or_encoding_rejected` |
| 请求载荷禁止凭据/端点/身份自证/model 覆盖（6 字段） | `test_tc017_neg_request_payload_credential_or_override_fields_rejected` |
| Reranker indices 唯一/范围/整数；scores 有限；数量=min(top_n, doc_count)；缺失/重复/空/越界/非数 | `test_tc017_neg_reranker_response_score_matrix_rejected`（10 例）、`test_tc017_neg_reranker_indices_and_count_matrix_rejected`（9 例）、`test_tc017_neg_reranker_count_must_equal_min_top_n_and_docs` |
| Reranker 请求形态/top_n 越界（14 例）发送前拒绝 | `test_tc017_neg_reranker_request_shape_rejected_pre_send` |
| 跨空间/跨维度/跨 metric/meta 不完整：RoutePolicy 排除；网关第二道防线（强制链）拒绝 EMBED_SPACE_MISMATCH，非法候选零 HTTP | `test_tc017_pos_route_policy_embedding_space_triple_key`、`test_tc017_neg_gateway_blocks_forced_cross_space_fallback_chain`（4 例） |
| 请求能力与画像不匹配拒绝 | `test_tc017_neg_request_kind_mismatch_with_profile_rejected` |
| 价格未知/修订错配/过期/未生效 → PRICE_UNKNOWN，零外发零预留（Embedding/Reranker × 4） | `test_tc017_neg_price_unknown_or_expired_fail_closed_zero_outbound`（8 例） |
| 429 退避上界/Retry-After 封顶；401/403 不重试；5xx 耗尽释放；取消 → PENDING 不假 0 | `test_tc017_neg_retry_429_respects_retry_after_and_is_bounded`、`test_tc017_neg_retry_after_beyond_cap_is_clamped`、`test_tc017_neg_401_403_never_retried_and_released`（4 例）、`test_tc017_neg_5xx_exhausted_released_and_attempts_recorded`、`test_tc017_neg_cancel_maps_to_pending_not_fake_zero_cost` |
| `rerank_required=True` 任何外部失败阻塞 + rerank_blocked 审计（500/401/429/非法索引）；可选降级仅合法 RRF；治理拒绝不降级；非法请求不降级 | `test_tc017_neg_rerank_required_blocks_any_failure_with_audit`（4 例）、`test_tc017_neg_rrf_degradation_rejects_missing_or_invalid_scores`（7 例）、`test_tc017_neg_governance_denial_never_masked_as_rrf_degradation`（4 例）、`test_tc017_neg_invalid_rerank_request_never_degrades_to_success` |

### 3.3 M03-FUNC（CONTRACT，工程必需）→ 建议 PASS（合同层）

`tests/contract/test_wp017_verify_contract.py` 15 函数 / 25 项全过：

| 检查点 | 独立测试 |
|---|---|
| 协议枚举封闭（仅 openai-compatible）、(协议,能力) 端点分派表、未知 fail-closed | `test_m03_func_endpoint_dispatch_matrix_per_protocol_and_kind` |
| Embedding/Reranker/chat 外部载荷白名单过滤 + model 画像注入；凭据/覆盖字段不过载荷 | `test_m03_func_embedding_and_rerank_payload_whitelist_model_injection` |
| ModelProfile meta：metric 缺省 cosine 边界；空 space/metric、维度≤0 拒绝；非 Embedding 禁伪造 embedding 字段（CHAT/RERANKER × 3） | `test_m03_func_embedding_metric_default_cosine_boundary`、`test_m03_func_embedding_profile_invalid_meta_rejected`（6 例）、`test_m03_func_non_embedding_profile_cannot_forge_embedding_fields`（6 例） |
| EmbeddingSpaceMeta 字段/observed_provider_revision/冻结/extra forbid | `test_m03_func_embedding_space_meta_observed_revision_and_frozen_contract` |
| ModelResponse 基类 17 字段集稳定；CapabilityModelResponse 扩展 5 字段；RerankCandidate/RerankOutcome 约束 | `test_m03_func_capability_response_extends_base_without_changing_base_fields` |
| 网关 Embedding/Reranker 响应契约字段（embedding_space/usage_source/price_revision/batch_size/usage_status） | `test_m03_func_gateway_embedding_response_contract_fields`、`test_m03_func_gateway_rerank_response_contract_fields` |
| Embedding meta 不完整发送前 EMBED_SPACE_MISMATCH | `test_m03_func_embedding_meta_incomplete_rejected_pre_send` |
| WP-016 chat / json_schema 原行为不回归；schema 违规诊断失败 | `test_m03_func_chat_and_json_schema_unchanged_through_gateway`、`test_m03_func_chat_json_schema_violation_is_diagnostic_failure` |
| price_revision 精确查找/未知 fail-closed | `test_m03_func_price_revision_exact_lookup_contract` |
| 请求不可自证身份/携带凭据/model 覆盖 | `test_m03_func_request_cannot_self_assert_identity_or_carry_model_override` |
| 真实 HttpxProviderAdapter 的两类端点路径/方法 | `test_m03_func_httpx_adapter_uses_protocol_specific_path_for_both_kinds` |

> 说明：M03-FUNC 合同层全过；「费用可追」的 price_revision 精确匹配在 M02 预占层的缺陷
> 记录于 **TC-017-INTEGRATION-2 / D-034-02**（整体结论不得据此宣称费用可追 PASS）。

### 3.4 M03-EDGE（SECURITY，工程必需）→ 建议 FAIL（1 条保留失败断言）

`tests/security/test_wp017_verify_security.py` 10 函数 / 18 项：17 passed、**1 failed**。

| 检查点 | 独立测试 | 结果 |
|---|---|---|
| 成功/失败路径审计、异常 to_problem、日志无 secret/原文 | `test_m03_edge_audit_error_and_logs_have_no_secret_or_raw_text` | PASS |
| 无外发授权 → 零 HTTP 零预留零结算（两类） | `test_m03_edge_no_egress_authorization_zero_transport_zero_reservation`（2 例） | PASS |
| 无密钥 → PROVIDER_AUTH 不重试、零传输、预留释放（两类） | `test_m03_edge_missing_secret_is_auth_failure_no_transport_and_released`（2 例） | PASS |
| 429 尊重 Retry-After + 有界（两类） | `test_m03_edge_429_respects_retry_after_and_is_bounded`（2 例） | PASS |
| 401/403 不重试（两类 × 2） | `test_m03_edge_auth_failures_not_retried_for_both_capabilities`（4 例） | PASS |
| 200 截断/非法 JSON → MODEL_SCHEMA_INVALID 不重试、释放 | `test_m03_edge_malformed_json_response_is_typed_failure_without_retry`（2 例） | PASS |
| 取消 → EFFECT_UNKNOWN → PENDING（两类） | `test_m03_edge_cancel_maps_to_pending_not_fake_zero_for_both`（2 例） | PASS |
| 配额成功/失败对称性（真实 RateLimiter） | `test_m03_edge_quota_accounting_symmetric_on_success_and_failure` | PASS |
| **并发配额扣减一致（真实 RateLimiter concurrency_limit=1）** | `test_m03_edge_quota_rejected_concurrent_call_must_not_release_outer_slot` | **FAIL（D-034-01）** |
| 主备（同空间）均不可用 → 明确失败、零结算、不伪造向量 | `test_m03_edge_primary_and_same_space_backup_both_unavailable_no_output` | PASS |

### 3.5 TC-017-INTEGRATION-2（INTEGRATION，工程必需）→ 建议 FAIL（1 条保留失败断言）

`tests/integration/test_wp017_verify_integration.py` 11 项：10 passed、**1 failed**。真实 PG
`s01_migration_test_ds0034`（0005 单 head）+ 真实 `httpx.HTTPTransport` + 线程内本机
`HTTPServer`（127.0.0.1 随机端口，非 MockTransport）+ 真实 M01 `EgressPolicy`(LocalLoopback
测试子类)/`AuditWriter` + 真实 M02 `PgBudgetService`/`PriceRegistry` + `StandardGovernancePort`/`ModelGateway`；
每用例独立 uuid4 tenant/root，不清理/不删库。

| 检查点 | 独立测试 | 结果 |
|---|---|---|
| Embedding 批量真实 HTTP 乱序 index 恢复 + PG 预占→结算→回执→meta→余额守恒→审计 | `test_tc017_integration_2_embedding_batch_real_http_pg_settle_cost` | PASS |
| 真实 HTTP 维度错误 → 拒绝、PG released、零回执、余额恢复 | `test_tc017_integration_2_embedding_dimension_mismatch_releases_pg` | PASS |
| 真实 HTTP 缺 usage → estimated 按上界结算 actual_minor=2（非 0） | `test_tc017_integration_2_embedding_estimated_usage_settled_nonzero_pg` | PASS |
| 真实 HTTP 429 重试：budget_attempt / usage_reconciliation / repair_key；仅结一次 | `test_tc017_integration_2_429_retry_attempt_ledger_and_settle_once_pg` | PASS |
| Reranker top_n 真实 HTTP 成功 → 校验索引/分数、PG receipt 80 minor、审计计数 | `test_tc017_integration_2_rerank_top_n_success_pg_cost` | PASS |
| 必选重排失败阻塞（rerank_required=True）→ 释放、无回执、rerank_blocked | `test_tc017_integration_2_rerank_required_failure_blocks_releases_pg` | PASS |
| 可选重排失败 RRF 降级 → source/score_source=rrf、response=None、PG 释放 | `test_tc017_integration_2_rerank_optional_rrf_rrf_degrades_releases_pg` | PASS |
| 跨空间零调用 + 同空间回退成功 → PG [released, settled]、1 回执、审计 vector_space | `test_tc017_integration_2_cross_space_excluded_same_space_fallback_pg` | PASS |
| **画像钉住 rev1 时预占必须用 rev1（price_revision=1/reserved_minor=200）** | `test_tc017_integration_2_pinned_price_revision_pg_reservation_and_receipt` | **FAIL（D-034-02）** |
| 价格未知 → PRICE_UNKNOWN、零 HTTP、零 PG 预占/回执、余额全额 | `test_tc017_integration_2_unknown_price_zero_http_zero_pg` | PASS |
| 真实 HTTP 重复 index（Embedding/Reranker）→ MODEL_SCHEMA_INVALID、PG released | `test_tc017_integration_2_invalid_index_responses_release_pg` | PASS |

### 3.6 TC-017-MODEL-1（MODEL，IN02，非工程必需）→ **BLOCKED**

未执行（IN02 `NOT_PROVIDED`：无获批真实 Embedding/Reranker provider、合同/区域、真实预算与
secret 渠道）。本文件全部测试均使用虚构 fixture / 本机回环 HTTP；**不得**以此冒充真实 MODEL 轨。
IN01 同 `NOT_PROVIDED`（真实 issuer 不涉本 WP）。

## 4. 命令、退出码与实测计数（真实执行，2026-12-26）

### 4.1 基线（A09 提交 `3ab035e`，新测试加入前）

| 命令 | 退出码 | 实测 |
|---|---:|---|
| `uv run pytest tests/unit -q`（离线） | 0 | **381 passed**（1 warning） |
| `uv run pytest tests/security -q -m security`（离线） | 0 | **56 passed** |
| `uv run pytest -q -m contract`（离线） | 0 | **48 passed**, 518 deselected |
| `uv run pytest tests/integration -q -m integration`（PG 隔离库 + Redis db1） | 0 | **87 passed**（1 warning） |
| `uv run alembic heads` / `upgrade head` / `current` | 0 | `0005 (head)` / 0001→0005 / `0005 (head)` |

### 4.2 加入 STEP-034 独立验证测试后（最终）

| 命令 | 退出码 | passed | failed | skipped |
|---|---:|---:|---:|---:|
| `uv run pytest tests/unit -q` | 0 | **527**（381+146） | 0 | 0 |
| `uv run pytest tests/security -q -m security` | **1** | **73**（56+17） | **1** | 0 |
| `uv run pytest -q -m contract` | 0 | **73**（48+25） | 0 | 0 |
| `uv run pytest tests/integration -q -m integration` | **1** | **97**（87+10） | **1** | 0 |

失败项（保留断言行，未 skip/xfail/弱化）：
- `tests/security/test_wp017_verify_security.py::test_m03_edge_quota_rejected_concurrent_call_must_not_release_outer_slot`
  → 实际 `[('second','QUOTA_EXCEEDED'),('third','SUCCESS')]`，期望两者均 `QUOTA_EXCEEDED`。
- `tests/integration/test_wp017_verify_integration.py::test_tc017_integration_2_pinned_price_revision_pg_reservation_and_receipt`
  → 实际 `budget_reservation.price_revision=2`（期望 1）。

### 4.3 回归（既有用例复跑）

| 命令 | 退出码 | 实测 |
|---|---:|---|
| 12 项缺陷/F6/AD-1 回归：wp015_verify integration 3 例 + `test_wp016_f6_attempt_reconciliation.py` 2 例 + `wp016_security::test_payload_content_absent_from_error_details` + unit wp015_remediation 4 例 + unit wp015_verify 2 例 | 0 | **12 passed** |
| WP-016 关键回归 11 例：stream 首输出前重试/429 退避/断流有输出后禁跨模型续流/schema 发送后非法/取消 PENDING/ happy settles（6）；adapter 401/429/流中断（3）；gateway 同等级回退 + schema 违规不泄露值（2） | 0 | **11 passed** |
| （集成轨 87 既有用例含真实 HTTP SSE 流式、429 Retry-After、断流 partial PENDING 等） | 包含于 §4.2 integration 运行 | 全部通过 |

### 4.4 质量门禁与冻结/锁核对

| 命令 | 退出码 | 实测 |
|---|---:|---|
| `uv run ruff check src tests tools migrations` | 0 | `All checks passed!` |
| `uv run mypy` | 0 | `Success: no issues found in 49 source files` |
| `uv run python tools/check_comments.py` | 0 | PASS（新增 5 文件均中文多行 Docstring） |
| `uv run python tools/check_architecture.py` | 0 | PASS |
| `uv run python tools/check_secrets.py` | 0 | PASS（合成测试密钥常量改名 `_KEY`，无硬编码密钥） |
| `uv run python tools/validate_starter.py --self-test` | 0 | Negative fixture checks 4；`Static package PASS | modules=27 | phases=13 | work_packages=78 | steps=156 | requirements=150 | cases=368 | gates=17` |
| `git diff 60f3f218c567df5bb57b86d718156da7e8e76682..HEAD --name-only -- specs execution PACKAGE_MANIFEST.sha256 pyproject.toml uv.lock tests/conftest.py migrations` | 0 | **空**（冻结域/锁/迁移零改动） |
| `git diff 60f3f21..HEAD --name-only`（本验证提交后） | 0 | 仅本任务新增 5 个测试/helper + 本证据（相对 3ab035e 仅新增文件，无删改既有） |
| `git status --porcelain`（提交后） | 0 | **空**（工作树清洁；.venv/缓存未入库） |

## 5. 真实 PG 抽样证据（隔离库 `s01_migration_test_ds0034`，2026-12-26）

独立 probe 以全新 uuid4 租户运行（不复用 A09 库），`budget_reservation` / `usage_receipt` /
`budget_attempt` / `usage_reconciliation` / `budget_ledger` 行回查如下：

**A. Embedding 批量成功（输入 3 条，usage.prompt_tokens=30，价格 rev1 input_per_1k=0.002 CNY）**
- tenant `02041fa8-fdcc-4b05-bb23-15c0823ca8e9`
- budget_reservation `be977f4d-802a-4169-9851-5ae93ab5e5df`：`status=settled`、`reserved_minor=200`、
  `price_revision=1`、`worst_case_tokens=101`、`parent_reservation_id=Null`
- usage_receipt `249a77d6-2bfc-4f28-b4ec-45b0b83a1816`：`actual_minor=60`、`currency=CNY`、
  `status=settled`、`idempotency_key=internal:b613eea2-…:3a1e7ea6-…`
- budget_ledger 余额：`available=999940, reserved=0, spent=60`（和=1,000,000 minor）
- 响应 `cost=("0.00006","CNY")`、`price_revision=1`；审计 `vector_space={space:"space-integration",dimensions:4,metric:"cosine",…}`

**B. 429 重试 → 0005 对账表（首次 429 Retry-After:0，第二次 200/usage=10）**
- tenant `bde1ff37-e51f-46a6-9aee-8bd4c3910110`
- budget_reservation `5543d31b-ef15-4a8b-8d23-651f7cc092ae`：`status=settled`、`reserved_minor=200`、`price_revision=1`
- budget_attempt ⋈ usage_reconciliation：`ordinal=1`、`outcome=rate_limit`、`status=abandoned`、
  `repair_key=attempt:5543d31b-ef15-4a8b-8d23-651f7cc092ae:1`
- usage_receipt `b80997bb-59a0-4c05-9c40-1c7bf921b2a8`：`actual_minor=20`（仅 1 行，最终成功结算一次）
- 余额 `available=999980, reserved=0, spent=20`；`gateway.attempt_records()` = `(1, "rate_limit")`

**C. 维度错误 → released（真实 HTTP 返回 2 维 != 画像 4）**
- tenant `126e64fb-2d69-47d1-abef-fd945524b28c`；错误 `EMBED_SPACE_MISMATCH`
- budget_reservation `4c048bc8-9747-42d2-94f7-a59364a08a9d`：`status=released`、`reserved_minor=200`、`price_revision=1`
- usage_receipt：0 行；余额恢复 `available=1000000, reserved=0, spent=0`
- 审计 `model_gateway.invoke allowed=False`

**D. 缺陷 D-034-02 复现样本（画像 price_revision=1，注册表同时有 rev1=0.002 / rev2=0.004）**
- tenant `b1202b52-7182-4056-abc4-0cbe7a74d332`
- 响应 `cost=("0.00002","CNY")`、`price_revision=1`；usage_receipt `fefb6d88-7831-4062-a6da-40e48ab5126e`
  `actual_minor=20`（rev1 价，正确）
- **budget_reservation `32eec014-d52f-4ff7-845c-574885074dac`：`status=settled`、`reserved_minor=400`、
  `price_revision=2`（错误：应为 rev1 的 200 与 price_revision=1）**
- 余额 `available=999980, reserved=0, spent=20`（实际扣款正确、预占依据口径错误）

> 备注：隔离库数据为本次真实运行实测值，属于可回查的不可覆盖证据；测试使用独立 tenant/root，
> 不清理既有行，未触碰他人隔离库。

## 6. 缺陷清单（保留失败断言，未改 src / A09 测试）

### D-034-01（M03-EDGE · M03-R02 并发配额扣减不一致 · 严重度 高）
- **失败测试**：`tests/security/test_wp017_verify_security.py::test_m03_edge_quota_rejected_concurrent_call_must_not_release_outer_slot`
- **期望/实际**：外层调用在途（真实 `RateLimiter`，`concurrency_limit=1`）时，重入调用 B 被
  `QUOTA_EXCEEDED` 拒绝后，重入调用 C 仍必须被拒绝；实际 `[("second","QUOTA_EXCEEDED"),("third","SUCCESS")]`，
  C 触发真实 HTTP（`len(stack.requests)==2`），期望仅外层 1 次。
- **根因定位**：`src/industrial_ai/platform/model_gateway/gateway.py` `_invoke_once`：
  `quota_acquire`（L546）失败抛 `QUOTA_EXCEEDED` 后，`finally`（L599）仍无条件执行
  `self._policy.quota_release(request, profile)`；`StandardGovernancePort._quota_release_wrap`
  → `rate_limit.RateLimiter.release` 只要 `_inflight>0` 就减 1，于是把**外层在途调用**的并发槽位
  减掉。任何「acquire 前置失败（含 EGRESS_DENIED/状态拒绝）」的 rejected 调用同样会在并发场景下
  误减在途计数。
- **来源**：`finally` 块在基线 60f3f218 即存在（WP-016 遗留），非 A09 WP-017 新引入；但 M03-EDGE 是
  WP-017 的工程必需 Case，其冻结场景明确含「并发配额扣减一致」，被测对象当前不满足 → 保留 FAIL。
- **建议**（仅建议，未改代码）：仅在 `quota_acquire` 成功后置位 `acquired=True`，`finally` 仅在该置位时
  release（或让 release 携带占用凭据/幂等计数）；补并发拒绝后仍不超限的回归测试。

### D-034-02（TC-017-INTEGRATION-2 · 费用可追 / price_revision 精确匹配 · 严重度 高）
- **失败测试**：`tests/integration/test_wp017_verify_integration.py::test_tc017_integration_2_pinned_price_revision_pg_reservation_and_receipt`
- **期望/实际**：画像 `price_revision=1` 且同时有效 rev1(0.002)/rev2(0.004) 时，网关响应成本与
  usage_receipt 已正确用 rev1（0.00002 CNY / 20 minor）；但 `budget_reservation` 实际
  `price_revision=2`、`reserved_minor=400`，期望 `price_revision=1`、`reserved_minor=200`。
- **根因定位**：`StandardGovernancePort._reserve`（governance.py L222–243）只按
  `profile.effective_max_input()/output` 传 token，不传画像 `price_revision`；
  `PgBudgetService.reserve`（resources/ledger.py L674 `self._prices.cost_of(...)` 与 L715
  `price_revision=self._prices.current(model_profile_id).revision`）按当前最新价预占并记录其修订。
  WP-017 的 `_validate_request`/`_budget_check`/`_cost_for` 已钉住画像 rev，但预占/结算价格版本不一致。
- **影响**：预占价格版本与回执/响应不一致，费用可追性被破坏；若钉住旧版更贵（新版更便宜），
  最坏预占可能低于按画像 rev 计算的实际费用 → `PgBudgetService.settle` 返回 REJECTED（actual>reserved）
  使真实调用已发生后无法结算/对账。属冻结验收标准「费用可追」与任务要求「`price_revision` 精确匹配」的违背。
- **建议**（仅建议，未改代码）：预占与对账使用画像声明的 `price_revision`（经治理端口传参或在 M02
  预留/结算同口径按 profile revision 计价），并加多版本价格下的预占/结算一致回归。

## 7. 暴露的风险 / 观察（非本次 FAIL 判定项，供 A02/A04 参考）

1. **PRICE_UNKNOWN 无 correlation_id 明细**：`PriceRegistry.revision/current` 直接抛纯 `DomainError`
   （无 details、无关联 ID），经网关 `_validate_request`/`_budget_check` 原样上抛；与「统一
   TypedError 含可重试性及关联 ID」存在偏口（WP-016 既有口径，A09/A16 既有测试均未断言该字段）。
   本验证的该失败类断言未作为缺陷保留（测试仅断言 code/retryable 与零外发零预留终态）。
2. **rerank_with_degradation 的路由/预校验失败不写 rerank_blocked**：`_route.route(request)` 与
   适配器 `validate_request` 位于 `try` 之外；合法请求在 invoke 内部的所有治理拒绝（EGRESS_DENIED/
   PRICE_UNKNOWN/QUOTA_EXCEEDED/DATA_RESTRICTED）与外部失败均会写 rerank_blocked（已验证）。
   路由 ACL 拒绝/非法请求阶段仅留 route/invoke 拒绝审计——若「任何失败」包括路由预校验失败，
   建议 A02/A04 裁定是否要求补 rerank_blocked。
3. **metric 缺省 cosine 的契约边界**：`ModelProfile` 对 Embedding 未声明 metric 归一为 `cosine`
   （A09 为兼容 WP-016 已验收画像的显式取舍）。本验证按此边界断言（缺省→cosine 并进入 meta/
   回退比较键）；是否满足冻结「metric/distance 必填」口径请 A13/A04 裁定。
4. **重排 Reranker 文档数不受 Embedding `batch_limit` 约束**：A09 按冻结口径仅 Embedding 套用
   batch_limit/max_batch_size，Reranker 由窗口上界约束；本验证沿此口径，未发现违背冻结文本。
5. **Redis db1** 执行前实测空；集成轨（既有测试）写入 3 个 celery/kombu 键，仅在本任务隔离 db。
6. 其余检查（向量空间三键回退、跨空间第二道防线、RRF 降级标记、费用唯一结算/attempt 台账、
   审计脱敏、非 Embedding 禁伪造 meta、chat/结构化输出回归）均通过（详见 §3）。

## 8. 阻塞与边界

- **TC-017-MODEL-1 = BLOCKED**：IN02 `NOT_PROVIDED`（无获批真实 Embedding/Reranker provider）；
  IN01 同 `NOT_PROVIDED`（真实 issuer 不涉本 WP）。
- 未发起任何真实外网/付费调用；本地 HTTP 服务仅为测试受控 fixture（127.0.0.1，随机端口），
  不代表真实商业 provider，亦不代表「真实 API 三类及流式」已验证。
- 未写 `LEDGER.json` / `HANDOFF` / 冻结文件；未 merge/push/改 master / integration/ds-S02。
- 复验≠验收：建议 A02 指派缺陷整改（D-034-01/D-034-02）后由 A16 复验，再由 A04 验收。
