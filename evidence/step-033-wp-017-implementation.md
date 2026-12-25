# DS-0031｜STEP-033 WP-017 Embedding 及 Reranker 实施

- 执行者：A09·DS AI架构
- 派发：A02·DS 项目管理（依 A01·DS 本轮补充指令）
- 时间：2026-12-25（UTC+08:00）
- 结论先行：**WP-017 实施交付，自检全部门禁通过（建议 STEP-033 state=IMPLEMENTED；自检不等同验收，待 A13 复核 / A16 STEP-034 验证 / A04 验收）**。落地两类外部 API 适配（Embedding `/embeddings`、Reranker `/rerank` 的协议分派与请求/响应校验）、向量空间 meta、维数/批量/重排校验、受控 RRF 降级、价格 revision 精确计费与 M01/M02 全链路治理；`TC-017-MODEL-1` 因 IN02 NOT_PROVIDED 保持 **BLOCKED**，未真实外发、未付费调用、无本地模型、未伪造重排分数。

## 1. 基线、worktree、分支与提交

| 项 | 值 |
|---|---|
| 项目仓库（只读主仓） | `D:\Project\ai企业知识库问答-implementation`（master f947967 未动） |
| 基线 | `integration/ds-S02` @ `60f3f218c567df5bb57b86d718156da7e8e76682` |
| 自建 worktree | `C:\Users\s\Doubao\chats\2026-12-22\new-chat\enterprise-agent-team\workspace\ds\A09-ai-architect\worktrees\DS-0031` |
| 自建分支 | `feat/ds-DS-0031-step-033-wp-017-impl`（自 60f3f218 拉出；未 merge/push/rebase/动 master/integration；未触碰旧 DS-0020 或 A13/A16/A04 worktree） |
| 实现+测试 commit | `fe4ec6438e082d3262eb7736c6ac480614d3ba1b`（WP-017 实现 6 个 src 文件 + 4 个新测试文件） |
| Python / 依赖 | Python 3.14.5；`uv sync --frozen` 成功；**未改 pyproject.toml / uv.lock，无新增依赖** |
| 真实环境 | PostgreSQL 16.14 `localhost:5432` 可达；Redis `localhost:6379` 可达；uv / pytest / ruff / mypy / alembic 均经 `uv run` 真实执行 |
| 隔离库 | **`s01_migration_test_ds0031`**（本任务新建，初始 0 表；`alembic heads`=0005 单 head；`alembic upgrade head` 升 0001→0005；`alembic current`=0005 (head)） |
| Redis 隔离 | 原拟 db15 实测非空（3 个既存 celery/kombu 键），未清理；改用**实测空库 db12**（`INDUSTRIAL_TEST_REDIS_URL=redis://localhost:6379/12`）；未触碰 /13 /14 |
| 执行环境 | 统一 `UV_NO_SYNC=1`、`PYTHONUTF8=1`；unit/security/contract 未设 PG 环境变量；alembic/integration 设 `INDUSTRIAL_DATABASE_URL`=`INDUSTRIAL_TEST_PG_URL`=`postgresql+psycopg://postgres@localhost:5432/s01_migration_test_ds0031`、`INDUSTRIAL_TEST_REDIS_URL=redis://localhost:6379/12` |
| 冻结域 | 未改 `specs/**`、`execution/**`（含 LEDGER/HANDOFF/EXECUTION_GRAPH/TEST_CASES）、`platform/security/**`、`platform/resources/**`、`platform/releases/**`、`migrations/**`、`contracts/**`、`PACKAGE_MANIFEST.sha256`、`pyproject.toml`、`uv.lock`、`tests/conftest.py`、`tests/integration/test_s02_platform.py` 及既有 WP-013/014/015/016 测试 |

## 2. 改动文件清单

| 路径 | 变更 | 对应验收点 |
|---|---|---|
| `src/industrial_ai/platform/model_gateway/embedding_rerank.py` | **新**：`EmbeddingApiAdapter` / `RerankerApiAdapter`（两类外部 API 适配）、`resolve_endpoint_path`（(protocol, capability)→路径显式分派表，未知组合 fail-closed）、`build_capability_payload`；Embedding input 形态/批量/dimensions/encoding_format 校验与响应 `data[].index` 对齐恢复原顺序、条数/维度/有限值校验；Reranker query/documents/top_n 校验与 `results[].index/score` 唯一/范围/数量/有限值校验（兼容 `relevance_score` 别名）；错误只含脱敏结构诊断 | 两类外部 API 适配、维数、批量、重排校验；M03-R01/R02 |
| `src/industrial_ai/platform/model_gateway/contracts.py` | 改：新增 `EmbeddingSpaceMeta`（space/dimensions/metric/profile_revision/observed_provider_revision）、`CapabilityModelResponse`（基类兼容的扩展响应：embedding_space/rerank_indices/usage_source/price_revision/batch_size）、`RerankCandidate`、`RerankOutcome`；`ModelProfile` 向量空间 meta 校验/归一（Embedding 缺省 metric 归一 cosine；dimensions<=0/空串拒绝；非 Embedding 携带 embedding 字段拒绝）；`embedding_space_meta()` 辅助 | 向量空间 meta；不得跨空间；M03-R01 |
| `src/industrial_ai/platform/model_gateway/gateway.py` | 改：发送前 Embedding meta 完整性 + 请求形态/批量/窗口校验、Reranker 形态/窗口校验；价格 revision 发送前精确校验（fail-closed）；`_normalize` 接入两类适配器校验并按 index 恢复顺序/校验重排；usage 提取（provider 缺失/非法/0 → 保守上界估算并标 `usage_source=estimated`，绝不假 0）；`_record_cost` 按画像 price_revision 用 Decimal 精确计费并回传 `price_revision`；成功/回退审计补最小向量空间 meta；Embedding 回退链二次防线（跨空间拒绝 `EMBED_SPACE_MISMATCH`）；新增 `rerank_with_degradation`（关键业务阻塞 / 可选基于既有 RRF 降级且显式标记来源与分数来源并审计） | 向量空间 meta、回退/降级、费用可追、M03-R01/R02 |
| `src/industrial_ai/platform/model_gateway/adapter.py` | 改：`_endpoint_path` 改为按 `(ProviderProtocol, ModelKind)` 查表（读 `ResolvedProvider.provider.protocol`，内联目录回退冻结协议），不再写死 `_endpoint_path(kind).get(..., chat)`；非流式 JSON 解码补 UnicodeDecodeError 诊断（MODEL_SCHEMA_INVALID） | 协议分派、非法响应诊断 |
| `src/industrial_ai/platform/model_gateway/governance.py` | 改：`_budget_check` 按画像声明 `price_revision` 精确校验（`prices.revision`，错配/未知/过期均 PRICE_UNKNOWN）；`_settle` 新增 `_cost_for` 按同一 revision 用 Decimal 计算成本（与网关响应成本口径一致，旧画像不被 registry 新版本价格替换） | 费用可追、价格 revision、M02 结算口径 |
| `src/industrial_ai/platform/model_gateway/routing.py` | 改：Embedding 回退兼容性要求 `space + dimensions + metric` 三者一致（用 `embedding_space_meta()`；meta 不完整视为未验证，不进任何回退链） | 同已验证空间才可隐式回退；不得跨空间替换 |
| `src/industrial_ai/platform/model_gateway/__init__.py` | 改：导出 `EmbeddingSpaceMeta`、`CapabilityModelResponse`、`RerankCandidate`、`RerankOutcome`、`EmbeddingApiAdapter`、`RerankerApiAdapter`、`resolve_endpoint_path` | 公开契约 |
| `tests/unit/test_wp017_embedding_rerank.py` | **新**（24 用例）：Embedding 单条/批量/乱序 index 恢复/缺 index 单条兼容/空与非法响应/条数维度有限值/请求形态批量窗口/meta 不完整/同空间回退与跨空间(space/dim/metric)拒绝/usage 缺失估算/价格未知过期错配零外发零预留/重试 attempt 登记/401 不重试 429 有限重试/5xx 释放/取消 PENDING/Reranker 正向、别名、top_n、空/缺失/重复/越界/非数/数量不符/必选阻塞/可选 RRF 降级/非法 RRF/治理拒绝不降级/非法请求不降级 | TC-017-POS / TC-017-NEG |
| `tests/contract/test_wp017_contract.py` | **新**（12 用例）：ModelProfile 向量空间 meta 合同/非 Embedding 禁伪造/price_revision 必填/batch_limit 优先；协议枚举封闭与端点分派；Embedding/Reranker 请求载荷白名单与响应合同；chat 载荷兼容；`ModelResponse` 基类字段集稳定 + 扩展子类字段；请求禁 api_key/base_url/model；网关端到端路径/载荷/model 注入/meta/索引/价格 revision；价格未知 fail-closed | M03-FUNC |
| `tests/security/test_wp017_security.py` | **新**（9 用例，真实 M01 EgressPolicy/AuditWriter + M02 BudgetService）：日志/异常/审计无 secret 与原文；无外发授权零传输零预留；跨空间候选不调用/不伪造；同空间回退审计空间 meta；401 不重试/429 有限重试/5xx 释放；usage 缺失估算并结算非 0；必须重排失败阻塞 + 可选 RRF 降级标记 + 异常重排索引拒绝；取消 PENDING；请求禁凭据/覆盖字段与非白名单参数过滤 | M03-EDGE |
| `tests/integration/test_wp017_integration.py` | **新**（7 用例；真实 PG 隔离库(0005) + PgBudgetService + StandardGovernancePort + 真实 HTTPTransport + 线程内 HTTPServer 127.0.0.1；无 MockTransport）：Embedding 批量乱序恢复/PG 预占→结算/回执/余额恒等/审计/成本；5xx 重试 attempt 落 `budget_attempt`+`usage_reconciliation`（迁移 0005）且只结算一次；维度错误与 5xx 释放零回执；Reranker 真实 HTTP 成功结算；重排非法索引/必选失败阻塞/可选 RRF 降级（PG 预留均释放）；跨空间不调用+同空间回退成功结算；价格未知零 HTTP 零 PG 预留 | TC-017-INTEGRATION-2 |
| `evidence/step-033-wp-017-implementation.md` | **新**：本证据（不提交 .venv/缓存/临时文件） | — |

## 3. 命令与退出码（真实执行，2026-12-25 UTC+08:00）

| 命令 | 退出码 | 实测结果 |
|---|---:|---|
| `git worktree add -b feat/ds-DS-0031-step-033-wp-017-impl <worktree> integration/ds-S02` | 0 | worktree 自建成功，HEAD=60f3f218c567df5bb57b86d718156da7e8e76682 |
| `uv sync --frozen` | 0 | 新建 `.venv`，依赖锁未改写 |
| `uv run alembic heads`（隔离库 env） | 0 | `0005 (head)`（单 head） |
| `uv run alembic upgrade head`（隔离库 env） | 0 | `0001→0002→0003→0004→0005` 全量迁移成功 |
| `uv run alembic current`（隔离库 env） | 0 | `0005 (head)` |
| `uv run pytest tests/unit -q`（离线，未设 PG 变量） | 0 | **381 passed**, 1 warning（基线 357 + WP-017 新增 24；0 failed / 0 skipped） |
| `uv run pytest tests/security -q -m security`（离线） | 0 | **56 passed**（基线 47 + WP-017 新增 9；0 failed / 0 skipped） |
| `uv run pytest -q -m contract`（离线） | 0 | **48 passed**, 518 deselected, 1 warning（基线 36 + WP-017 新增 12） |
| `uv run pytest tests/integration -q -m integration`（PG 隔离库 + Redis db12） | 0 | **87 passed**, 1 warning（基线 80 + WP-017 新增 7；0 failed / 0 skipped） |
| `uv run pytest <9 个既有 test_defect_* + test_wp016_f6 2 例 + test_payload_content_absent_from_error_details(AD-1)>`（integration 项带 PG 隔离库 env；`-m "unit or integration or security"`） | 0 | **12 passed**, 39 deselected（逐项回归：WP-015 defect004/005 四例 + WP-015 verify 两例 + WP-016 F6 两例 + AD-1 + 集成 test_defect 三例） |
| `uv run ruff check src tests tools migrations` | 0 | `All checks passed!` |
| `uv run mypy` | 0 | `Success: no issues found in 49 source files` |
| `uv run python tools/check_comments.py` | 0 | 注释规范检查 PASS（模块/公开对象多行中文 Docstring，无伪注释/占位） |
| `uv run python tools/check_architecture.py` | 0 | 分层架构检查 PASS（含全包 PEP649） |
| `uv run python tools/check_secrets.py` | 0 | 密钥扫描 PASS（未发现硬编码密钥） |
| `uv run python tools/validate_starter.py --self-test` | 0 | Negative fixture checks: 4；`Static package PASS | modules=27 | phases=13 | work_packages=78 | steps=156 | requirements=150 | cases=368 | gates=17` |
| `git diff 60f3f218..HEAD --name-only -- specs execution PACKAGE_MANIFEST.sha256 pyproject.toml uv.lock tests/conftest.py tests/integration/test_s02_platform.py migrations` | 0 | **空**（冻结域/锁/迁移零改动） |
| `git status --porcelain`（实现+测试 commit 后、证据文件写入前） | 0 | 空（工作树清洁；证据 docs 提交随后单独入库） |

## 4. Case ↔ 实现 ↔ 测试映射（冻结口径逐条）

### 4.1 TC-017-POS（OFFLINE，工程必需）→ 自检 **PASS**
- 两类外部 API 协议正向：unit `test_embedding_single_string_meta_tokens_cost_and_audit`（POST `/v1/embeddings`、载荷 `{input, model}`、向量/usage/成本）、`test_rerank_success_validates_indices_scores_top_n_and_audit`（POST `/v1/rerank`、`{query,documents,top_n,model}`、索引/分数）；contract `test_gateway_embedding_and_rerank_end_to_end_protocol_contract`、`test_embedding_adapter_request_and_payload_contract`、`test_reranker_adapter_request_and_payload_contract`。
- 批量/原始顺序恢复：unit `test_embedding_batch_out_of_order_restores_original_order`（data index [2,0,1] → 向量按输入顺序恢复）；integration `test_embedding_real_http_pg_reserve_settle_receipt_meta_and_cost`（真实 HTTP 倒序返回 → 恢复原顺序）。
- 向量空间 meta：contract `test_embedding_profile_meta_contract_and_non_embedding_cannot_forge`、`test_wp017_response_extension_fields_and_base_response_stability`（`EmbeddingSpaceMeta`）；unit/integration 响应 `embedding_space` = space/dimensions/metric/profile_id/observed_provider_revision，成功审计 `vector_space` 回传最小 meta。
- 重排索引/分数：unit `test_rerank_success_validates_indices_scores_top_n_and_audit`、`test_rerank_relevance_score_alias_and_provider_usage`；integration `test_rerank_real_http_pg_reserve_settle_validated_indices_and_cost`。
- 费用/预算/审计：unit `test_embedding_single_string_meta_tokens_cost_and_audit`、`test_embedding_retry_attempts_recorded_and_settled_once`；integration `test_embedding_real_http_pg_reserve_settle_receipt_meta_and_cost`（PG 实采样见 §5）；security `test_wp017_unknown_usage_estimated_and_settled_not_zero`。
- 受控降级成功路径（可选 RRF）：unit `test_reranker_failure_optional_rrf_degradation_marked_and_audited`、security `test_wp017_rerank_required_blocks_optional_rrf_degrades_marked`、integration `test_rerank_invalid_index_releases_and_required_failure_blocks_in_pg`。

### 4.2 TC-017-NEG（OFFLINE，工程必需）→ 自检 **PASS**
- 重排异常：unit `test_rerank_response_index_score_and_count_validation_matrix`（空/缺失/重复/越界/负值/bool/字符串 index/score 缺失/None/字符串/bool/NaN/Inf/数量不符/超 top_n）、`test_rerank_request_shape_top_n_and_batch_rejected_pre_send`（query/documents/top_n/窗口）、`test_reranker_failure_required_blocks_without_fake_scores`、`test_reranker_degradation_requires_valid_rrf_and_does_not_mask_governance`、`test_rerank_invalid_request_never_degrades_to_success`。
- Embedding 异常：unit `test_embedding_batch_missing_duplicate_or_invalid_index_rejected`、`test_embedding_empty_or_malformed_response_rejected`、`test_embedding_count_dimension_and_value_validation`（条数/维度/非数值/bool/NaN/Inf/空向量/缺 embedding）、`test_embedding_request_shape_and_batch_limit_rejected_pre_send`（超批量上限→DOC_LIMIT）、`test_embedding_input_window_limit_rejected_pre_send`、`test_embedding_meta_incomplete_rejected_and_non_embedding_cannot_forge`。
- 跨空间回退拒绝：unit `test_embedding_cross_space_dim_and_metric_candidates_not_in_fallback_chain`、`test_embedding_gateway_rejects_cross_space_chain_from_custom_route_policy`；security `test_wp017_embedding_cross_space_candidates_never_called_or_fabricated`；integration `test_embedding_cross_space_excluded_and_same_space_fallback_settled_in_pg`；routing `RoutePolicy._compatible` 要求 space+dimensions+metric 一致且 meta 完整。
- 降级/阻塞：见 4.1 降级项 + security `test_wp017_rerank_required_blocks_optional_rrf_degrades_marked`（必选失败→PROVIDER_UNAVAILABLE、预留释放、`rerank_blocked` 审计；不返回假分数）；治理拒绝不降级。
- 429/401/5xx/取消/计费未知：unit `test_embedding_401_no_retry_and_429_retry_bounded`、`test_embedding_5xx_exhausted_release_and_cancel_pending`、`test_embedding_usage_missing_or_invalid_estimated_not_zero`、`test_embedding_price_unknown_or_expired_zero_transport_zero_reserve`；security `test_wp017_401_no_retry_and_429_retry_bounded_for_embedding_and_rerank`、`test_wp017_cancel_maps_to_pending_no_fake_zero_cost`、`test_wp017_unknown_usage_estimated_and_settled_not_zero`；integration 重试/失败/价格未知用例。
- 非法响应/截断：adapter 非 2xx 分类与非法 JSON → MODEL_SCHEMA_INVALID（既有 WP-016 adapter 测试全通过 + 新增适配器解析校验覆盖空 `data`/空 `results`/缺字段）；真实 HTTP 维度错误 integration。
- 无假成功：全部失败路径均由 GatewayError 抛出并在 `_invoke_once` 释放预留/审计 `allowed=False`；重排非法响应不返回 `scores`；Embedding 维度/条数/有限值失败不返回 `vectors`。

### 4.3 TC-017-INTEGRATION-2（INTEGRATION，工程必需）→ 自检 **PASS**
`tests/integration/test_wp017_integration.py` 7/7：真实 PostgreSQL 16.14（隔离库 `s01_migration_test_ds0031`，已迁移 0005 单 head）+ `BudgetLedgerRepository`/`PgBudgetService` + 真实 M01 `EgressPolicy`（测试回环策略仅放行 `127.0.0.1`）与 `AuditWriter` + 真实 `HttpxProviderAdapter`/`HTTPTransport` + 本地 `HTTPServer`（127.0.0.1 随机端口，非 MockTransport）+ 真实 `StandardGovernancePort`/`ModelGateway`。真实数据库行回查：`budget_reservation`、`usage_receipt`、`budget_ledger`、`usage_reconciliation`、`budget_attempt`（0005）；无外网、无真实 provider、无付费调用。

### 4.4 M03-FUNC（CONTRACT，工程必需）→ 自检 **PASS**（`tests/contract/test_wp017_contract.py` 12/12）
协议枚举保持封闭（仍仅 `openai-compatible`，未擅自扩协议）；`(protocol, capability)` 端点分派（embedding=`/embeddings`、rerank=`/rerank`、chat 族=`/chat/completions`，未知组合 `PROVIDER_UNAVAILABLE`）；向量空间 meta 合同与非 Embedding 禁伪造；`ModelResponse` 基类字段集保持 17 字段不变（WP-016 合同测试通过），WP-017 扩展由 `CapabilityModelResponse` 子类承载；请求载荷禁凭据/model 覆盖；网关端到端路径/载荷/model 注入/meta/索引/价格 revision；价格未知 fail-closed。

### 4.5 M03-EDGE（SECURITY，工程必需）→ 自检 **PASS**（`tests/security/test_wp017_security.py` 9/9）
secret/原文不入日志、异常、响应序列化、审计（成功与失败路径）；无授权外发零传输零预留；跨空间不进入回退/不被调用；同空间回退审计空间 meta；401/403 不重试；429 有界重试；5xx 耗尽释放；取消 PENDING；usage 缺失估算不假 0；必选重排失败阻塞、可选 RRF 降级显式来源且不伪造重排分；请求载荷禁止 api_key/base_url/model，适配器过滤非白名单参数。

### 4.6 需求映射
- **M03-R01**：两类外部 API 适配、协议/参数/批量/窗口/模型修订/价格 revision/向量空间 meta、同空间显式回退、重排索引/范围/有限分数、429/5xx 重试边界与 401 不重试——见 §2、§4.1/4.2。
- **M03-R02**：TypedError（`GatewayError`/`DomainError`，错误码 + retryable + correlation_id）覆盖维度错误/空响应/非法协议/越界重复索引/非有限值/429/401/5xx/取消/计费未知/跨空间拒绝；审计/日志无 secret 与原文；费用生命周期与回执——见 §4.2/4.5、§5。
- **B17**：治理管理——M01 外发判定（目的/分级/目的地/授权/主体/区域）与 M02 预算生命周期（预占→按 revision 结算→失败释放→未知 PENDING）、审计、配额限流保持 WP-016 行为并经 WP-017 真实 HTTP/PG 用例复验。
- **R-017**：Embedding 及 Reranker 工作包实现与测试——本文件 §2-§5。

## 5. 费用/预算可追证据（真实 PG 抽样 + 审计）

真实 PG `s01_migration_test_ds0031`（2026-12-25，`tests/integration/test_wp017_integration.py` 实际运行；每用例独立 uuid4 tenant/root，不与共享库混用）：

1. **Embedding 批量成功**（`test_embedding_real_http_pg_reserve_settle_receipt_meta_and_cost`）：
   - 输入 3 条，provider `usage.prompt_tokens=30`；画像 `max_input_tokens=100`、`max_output_tokens=1`、`price_revision=1`、`input_per_1k=0.002 CNY`。
   - `budget_reservation`：1 行 `status=settled`、`reserved_minor=200`（最坏 100 in + 1 out 的预占 0.0002 CNY）、`price_revision=1`、`worst_case_tokens=101`。
   - `usage_receipt`：1 行 `actual_minor=60`（30/1000×0.002=0.00006 CNY）、`currency=CNY`、`status=settled`、`idempotency_key` 含请求 request_id（内部稳定 ID + request_id）；`budget_ledger` 余额 `available=999940, reserved=0, spent=60`，三者之和=1,000,000 minor（根预算 1 CNY）。
   - 响应 `cost=("0.00006","CNY")`、`price_revision=1`、`input_tokens=30`、`usage_source=provider`；成功审计 `model_gateway.invoke` 的 details 含 `vector_space={space:"space-wp017",dimensions:4,metric:"cosine",...}`、`price_revision=1`、`usage_source=provider`；审计无输入原文/secret。
2. **Embedding 5xx 重试 attempt 对账（迁移 0005）**（`test_embedding_retry_attempt_persisted_with_migration_0005`）：
   - 真实 HTTP 2 次调用（第 1 次 500，第 2 次 200）；`gateway.attempt_records()==[(1,"server_error")]`。
   - PG `budget_attempt` join `usage_reconciliation`：`ordinal=1`、`outcome=server_error`、`status=abandoned`、`repair_key=attempt:<reservation_id>:1`、tenant 一致。
   - 仅最终成功结算一次：`budget_reservation.status=settled`、`usage_receipt` 1 行 `actual_minor=20`（10 token×0.002/1000=0.00002 CNY）、余额 `available=999980, reserved=0, spent=20`。
3. **Embedding 维度错误 / 5xx 耗尽**（`test_embedding_dimension_error_and_provider_failure_release_in_pg`）：
   - 真实 HTTP 维度不符 → `EMBED_SPACE_MISMATCH`；`budget_reservation.status=released`、`usage_receipt` 0 行、余额恢复 `available=1,000,000, reserved=0, spent=0`。
   - 5xx 持续 → `PROVIDER_UNAVAILABLE`；真实 HTTP 1 次调用；预留 `released`、零回执、账本全额恢复；审计 `model_gateway.invoke allowed=False`。
4. **Reranker 成功**（`test_rerank_real_http_pg_reserve_settle_validated_indices_and_cost`）：
   - 真实 HTTP `/v1/rerank`，provider `usage.total_tokens=20`，画像 `price_revision=1`；响应 `rerank_indices=[2,1]`、`scores=[0.9,0.4]`（均经唯一/范围/数量校验）。
   - `budget_reservation`：`status=settled`、`reserved_minor=200`、`price_revision=1`；`usage_receipt`：1 行 `actual_minor=40`（20/1000×0.002=0.00004 CNY）、`CNY`；余额 `available=999960, reserved=0, spent=40`。
   - 成功审计 details：`rerank_result_count=2`、`price_revision=1`、`usage_source=provider`；无 query/documents 原文。
5. **Reranker 异常/必选阻塞/可选 RRF 降级**（`test_rerank_invalid_index_releases_and_required_failure_blocks_in_pg`）：
   - 真实 HTTP 重复 index → `MODEL_SCHEMA_INVALID`，PG 预留 `released`、零回执、余额恢复。
   - 必选重排失败（`rerank_required=True`）→ `PROVIDER_UNAVAILABLE`，PG 预留 `released`、零回执、审计 `model_gateway.rerank_blocked`（无 `rerank_degraded`）；不返回假分数。
   - 可选（`rerank_required=False`）且提供既有 RRF 分 → 返回 `RerankOutcome(source="rrf", degraded=True, response=None, candidates.score_source="rrf")`，不发起额外 HTTP 请求；PG 预留仍反映外部调用失败为 `released`；审计 `model_gateway.rerank_degraded` 记录 `source=rrf`、`score_source=rrf`、错误码。
6. **Embedding 跨空间/同空间回退**（`test_embedding_cross_space_excluded_and_same_space_fallback_settled_in_pg`）：
   - 真实 HTTP 记录 model 序列 `["embed-a","embed-b"]`（`embed-c` 跨空间从未调用）；同空间回退成功，响应 `embedding_space.space="space-wp017"`。
   - PG 预留两行 `["released","settled"]`；`usage_receipt` 1 行 `actual_minor=20`；余额 `available=999980, reserved=0, spent=20`；`model_gateway.fallback` 审计 `vector_space.space="space-wp017"`。
7. **价格未知 fail-closed**（`test_price_unknown_zero_http_zero_reservation_in_pg`）：
   - 未注册价格 → `PRICE_UNKNOWN`；真实本地 HTTP 调用 0 次；PG `budget_reservation` 0 行、`usage_receipt` 0 行、余额 `available=1,000,000, reserved=0, spent=0`；审计 `model_gateway.invoke allowed=False`。
8. **usage 缺失不假 0**（security/integration）：provider 无 usage/usage 非法/0 → `usage_source=estimated`、保守上界 token ≥1、成本按画像 revision Decimal 计算并结算；`usage_status` 保持既有 `settled` 语义，`usage_source` 区分准确与估算（响应 + 成功审计）。

> 备注：隔离库数据为本次真实运行实测值，属于可回查的不可覆盖证据；用例使用独立 tenant/root，不清理他人数据（测试未删除旧行；库 `s01_migration_test_ds0031` 由本任务创建）。实现未改 M02 表结构/迁移。

## 6. 关键设计口径（与冻结契约对齐）

- **向量空间 meta**：`EmbeddingSpaceMeta{space, dimensions>0, metric, profile_id, profile_revision, model_revision, observed_provider_revision}`；响应 `CapabilityModelResponse.embedding_space` 回传，成功/回退审计 details 记录最小 meta。`ModelProfile` 对非 Embedding 画像带 `embedding_space/dimensions/metric` 直接 `ValidationError`；Embedding 维度 <=0/空串 space/metric 构造期拒绝。为兼容已验收 WP-016 测试（历史 Embedding 画像只声明 space+dimensions 未声明 metric、routing 测试允许仅路由不调用），`ModelProfile` 对缺省 metric 归一为平台基线 `cosine` 并进入 meta；**缺失 space/dimensions 的 Embedding 画像在网关发送前（`_validate_request`）以 `EMBED_SPACE_MISMATCH` fail-closed 拒绝**，零外发。该兼容取舍已记录，供 A13 复核。
- **同空间回退**：`RoutePolicy._compatible` 对 Embedding 仅当 `space/dimensions/metric` 全一致且 meta 均完整才兼容；网关 `invoke` 在链循环中再做一次防线（自定义 RoutePolicy 返回跨空间链也拒绝，`EMBED_SPACE_MISMATCH`，不调用跨空间候选）。未隐式新建 generation（上层/契约处理）。
- **批处理与窗口**：仅对 Embedding 套用 `effective_batch_limit = batch_limit ?? max_batch_size`（发送前 DOC_LIMIT）；Reranker 文档规模不套用 Embedding batch_limit（冻结规格批量上限只约束 Embedding；由 `max_input_tokens` 保守上界与检索层 40→10 约束）；两者均在 M01/M02 前校验。
- **重排严格校验**：非空 results；数量必须等于 `min(top_n, doc_count)`（无 top_n 时 `doc_count`）；每项 dict；index 为非 bool 整数、`0<=index<doc_count`、全唯一；score（或兼容别名 `relevance_score`）为 bool 排除后的有限 int/float；任一不满足 → `MODEL_SCHEMA_INVALID`，不写 `scores`、不结算、释放预留。保留返回顺序并回传 `rerank_indices`。
- **降级**：`ModelGateway.rerank_with_degradation(request, rrf_scores=..., rerank_required=True)`。`rerank_required=True` 任何失败直接上抛并审计 `rerank_blocked`（不返回 RerankOutcome）；`rerank_required=False` 且失败属外部调用类（PROVIDER_AUTH/PROVIDER_UNAVAILABLE/RATE_LIMIT/MODEL_SCHEMA_INVALID）且提供了与 documents 等长、有限数值的既有 RRF 分时，才返回 `RerankOutcome(source="rrf", degraded=True, candidates[].score_source="rrf", response=None)` 并审计 `rerank_degraded`；治理拒绝（EGRESS_DENIED/PRICE_UNKNOWN/QUOTA_EXCEEDED 等）不降级；非法请求先预校验，绝不降级成功。
- **成本口径**：Embedding/Rerank 的 `input_tokens` 取 provider usage（`prompt_tokens`/`input_tokens`/`total_tokens` 中合法正值）；缺失/非法/0 时按载荷保守上界估算并 `usage_source=estimated`（不假 0）；`output_tokens=0`；网关响应与 StandardGovernancePort 结算均按画像 `price_revision` 用 `Decimal` 计算，`price_revision` 写入响应/预留/回执；发送前 `prices.revision(profile.price_revision)` 校验，未知/过期/错配 `PRICE_UNKNOWN` 零外发零预留。

## 7. 阻塞 / 遗留

1. **TC-017-MODEL-1（MODEL，IN02）→ BLOCKED**：IN02（获批真实 Embedding/Reranker provider、合同/区域、真实预算与 secret 配置途径）仍 `NOT_PROVIDED`。未发起任何真实外发/付费调用，未创建/使用真实 provider 凭证，未以本地 HTTPServer/MockTransport 工程轨冒充真实 MODEL 轨；正式轨仍待真实输入到位后由 A01/A02 安排。
2. **真实 provider 未验证**：真实供应商的 revision/口径/计费返回形态仅按冻结契约与兼容别名测试（provider usage、`relevance_score` alias 等），未经真实服务实测——属 MODEL 轨范围，当前不声称真实通过。
3. **未改台账/HANDOFF/LEDGER**：按派单要求未动冻结域；建议 STEP-033 state=**IMPLEMENTED**（最终状态仅 A01 裁定）；STEP-034 需待复核后由 A02 派发。
4. **自测期间发现并修正（均已回归，无遗留缺陷）**：
   - 直接给冻结基类 `ModelResponse` 增字段会破坏 WP-016 既有合同测试（字段集断言），改为 `CapabilityModelResponse(ModelResponse)` 子类扩展，基类字段集保持稳定；
   - 起初对 Reranker 也套用 Embedding `batch_limit`，复核冻结口径后移除（避免 M16 的 40→10 场景被默认 16 误拒；文档 ≤ 窗口上界与检索层约束）；
   - 临时文档扩写/密钥扫描整改引入测试文件 BOM/变量改名误替换（`SecretProvider` 等）与长行，已修复并复跑 ruff/check_comments/check_secrets 与全部四轨测试；
   - 以上为自测整改，未降级/跳过任何断言。
5. **观察**：Redis db15 非空（既存 celery/kombu 3 键）未污染，改用空 db12；共享库 `s01_migration_test` 未触碰，使用独占库 `s01_migration_test_ds0031`（初始 0 表，迁移 0005 成功）。

## 8. 自检结论

- 四轨真实执行：unit **381 passed**、security **56 passed**、contract **48 passed**、integration **87 passed**，全部退出码 0；0 failed / 0 skipped（本任务域）。
- 全部质量门禁：ruff / mypy / check_comments / check_architecture / check_secrets / validate_starter --self-test 退出码 0。
- 冻结/锁/迁移零改动（`git diff 60f3f218..HEAD` 限定域为空）；实现+测试提交 `fe4ec6438e082d3262eb7736c6ac480614d3ba1b`（证据文件提交随后单独入库）；提交后工作树清洁（证据入库后 `git status --porcelain` 为空），未提交 .venv/缓存/临时文件。
- 自检通过不等于验收；建议 STEP-033 `IMPLEMENTED`，请 A01/A02 安排 A13 复核 → STEP-034（A16 独立验证）→ A04 独立验收。**未发现本任务域内未关闭缺陷**。
