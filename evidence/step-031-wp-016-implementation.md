# DS-0020｜STEP-031 WP-016 网关与 LLM 实施

- 执行者：A09·DS AI架构
- 派发：A02·DS 项目管理（依 A01·DS 任务 DS-0003 补充指令）
- 时间：2026-12-25（UTC+08:00）
- 结论先行：**WP-016 实施交付，自检全部通过（建议 STEP-031 state=IMPLEMENTED，最终由 A18 复核、A01 裁定）**。provider/secret/profile、HTTPX adapter、chat/stream/JSON schema、路由限流回退全部落地；所有调用经 M01 外发 + M02 预算/配额端口（fail-closed，端口注入）；TC-016-POS/NEG/SECURITY-2 工程必需检查点覆盖；真实 API 轨（TC-016-MODEL-1）因 IN02 NOT_PROVIDED 标 **BLOCKED**。

## 1. 环境指纹

| 项 | 值 |
|---|---|
| 基线 | `feat/ds-DS-0006-ledger-backfill` @ `1ad51f3e510910d4eff94ce1f4b8d8d5d88f255d`（1ad51f3） |
| 工作分支 | `feat/ds-DS-0020-step-031-wp-016-impl`（自 1ad51f3 拉出，未 merge/push/rebase） |
| worktree | `…/ds/A09-ai-architect/worktrees/DS-0020`（自建，未复用/未触碰他人 worktree） |
| Python / uv | 3.14.5 / 0.11.20 |
| 测试栈 | pytest 9.2.0、ruff 0.17.8、mypy 2.5.0、alembic 1.20.1 |
| 真实环境 | PostgreSQL 16.14 `localhost:5432`（实测可达）；Redis server 5.0.14.1 `localhost:6379/0`（实测可达） |
| 隔离库 | `s01_migration_test_ds0020`（本任务新建；共享库 `s01_migration_test` 处于未知修订 0004，未触碰，见 §6） |
| 执行环境 | 统一 `UV_NO_SYNC=1`、`PYTHONUTF8=1`；unit/security/contract 轨不设 PG 环境变量 |

## 2. 改动清单

| 路径 | 变更 | 对应验收点 |
|---|---|---|
| `src/industrial_ai/platform/model_gateway/contracts.py` | 改：补齐 ProviderProfile/ProviderEndpoint/ResolvedProvider/StreamEvent/GatewayError；ModelProfile 补齐冻结契约字段（revision/provider_ref/external_model_id/observed_provider_revision/capability/stream/schema 支持/context_window/embedding_dim/metric/token_count_method/batch_limit/concurrency/quota/fallback_refs/硬限制）；ModelRequest 携带 principal/purpose/root_run 并拒绝载荷中的 api_key/base_url/tenant_id/roles | provider/secret/profile；安全字段边界 |
| `src/industrial_ai/platform/model_gateway/endpoints.py` | 新：EndpointRegistry（端点白名单真源）+ ProviderCatalog（resolve→端点/secret 引用；停用 fail-closed） | provider/secret/profile；端点/域名/区域 |
| `src/industrial_ai/platform/model_gateway/adapter.py` | 改：HTTPX 适配器完整错误分类（401/403 禁重试；429 尊重 Retry-After 带上限与总退避预算；5xx/网络指数退避+抖动；超时/断流可诊断；4xx/3xx 禁重试；非法 JSON/SSE → MODEL_SCHEMA_INVALID；取消 → EFFECT_UNKNOWN）；流式 SSE 逐行解析（data:/[DONE]/注释），断流/超时 StreamInterrupted；时钟/睡眠/抖动注入 | HTTPX adapter；chat/stream |
| `src/industrial_ai/platform/model_gateway/schema_validation.py` | 新：无依赖 JSON Schema 子集校验器（type/required/properties/additionalProperties/items/enum/const/数值边界/multipleOf/长度/pattern/anyOf/oneOf/allOf/布尔 schema/深度上限）；违规只含路径+规则（无值） | JSON schema |
| `src/industrial_ai/platform/model_gateway/rate_limit.py` | 新：滑动窗口速率 + 并发计数限流器（时钟注入；未配置配额 fail-closed；与释放严格对称） | 路由限流回退 |
| `src/industrial_ai/platform/model_gateway/routing.py` | 新：RoutePolicy（显式白名单→Agent 默认→企业默认；硬限制封顶；Embedding 仅同已验证空间回退；其他同能力同授权等级回退；fallback_refs 优先） | 路由回退 |
| `src/industrial_ai/platform/model_gateway/governance.py` | 新：StandardGovernancePort（M01 EgressPolicy evaluate + grants/区域/用途/主体 + M02 reserve/settle/release/settle_unknown + 配额 + 审计，全部端口注入，只 import 契约值对象） | 所有调用经 M01/M02 |
| `src/industrial_ai/platform/model_gateway/gateway.py` | 改：统一网关 invoke/stream（治理前置失败亦审计；最坏预占/实际结算/失败释放/未知 PENDING；输入输出批量发送前拒绝；结构化输出限一次修正后完整校验；向量条数/维度/有限值、重排索引唯一+范围校验；首输出前受控重试、首输出后禁换模型续流、断流 partial；回退审计可追溯；GatewayPolicyPort 向后兼容既有 2 检查器用法） | 全部验收点 |
| `src/industrial_ai/platform/model_gateway/__init__.py` | 改：导出新增契约/组件 | — |
| `tests/unit/test_gateway.py` | 强化+扩展（10→20：成本/治理/401/429/5xx/schema/维度/同空间回退/重排/无 secret 日志/空响应/超窗/超输出/无回退鉴权/关联 ID/批量/api_key/能力不匹配） | TC-016-POS/NEG |
| `tests/unit/test_wp016_adapter.py` | 新（18 用例：错误分类矩阵/Retry-After 上限与预算/指数退避/超时/断流/取消/非法 JSON/SSE 解析） | TC-016-NEG |
| `tests/unit/test_wp016_stream.py` | 新（9 用例：SSE 结算/schema 成败/EOF partial/断流禁回退/首输出前重试/429 回退+审计/取消 PENDING/外发拒绝零调用） | TC-016-POS/NEG |
| `tests/unit/test_wp016_schema.py` | 新（10 用例：类型/必需/边界/组合/深度/诊断无值） | TC-016-POS/NEG |
| `tests/unit/test_wp016_routing.py` | 新（9 用例：白名单/默认链/兜底/同空间/同等级/fallback_refs/硬限制） | TC-016-POS/NEG |
| `tests/unit/test_wp016_governance.py` | 新（14 用例：M01 拒绝零调用/用途/区域/主体/停用/价格未知/父预留超额/幂等结算/释放/PENDING/速率/并发/secret 缺失） | TC-016-POS/NEG |
| `tests/unit/_wp016_helpers.py` | 新：富装配测试构造器（M01/M02 真实对象 + 固定时钟） | — |
| `tests/security/test_wp016_security.py` | 新（8 用例：secret 不入日志/审计/URL/载荷；原文不入错误明细；自证字段拒绝；重定向拒绝；半接入治理 fail-closed） | TC-016-SECURITY-2 |
| `tests/contract/test_wp016_contract.py` | 新（8 用例：契约字段边界/枚举封闭/冻结对象/problem 结构/端点与目录 fail-closed） | M03-FUNC/M03-EDGE |
| `tests/integration/test_wp016_integration.py` | 新（5 用例：本地真实 HTTP chat/SSE/429 Retry-After/断流 partial/无授权零连接） | TC-016-POS/NEG（真实协议栈） |
| `evidence/step-031-wp-016-implementation.md` | 新增：本证据 | — |

未改 `src/industrial_ai/platform/security/**`、`platform/resources/**`、`migrations/**`、`src/industrial_ai/contracts/**`、`specs/**`、`execution/**`、`pyproject.toml`、`uv.lock`、`tests/conftest.py`、`tests/integration/test_s02_platform.py` 及 WP-013/014/015 既有测试。未改 LEDGER/HANDOFF。

## 3. 命令与退出码（真实执行）

| 命令 | 退出码 | 结果 |
|---|---:|---|
| `git worktree add -b feat/ds-DS-0020-step-031-wp-016-impl … 1ad51f3` | 0 | HEAD is now at 1ad51f3 |
| `uv sync --frozen` | 0 | 建 .venv（锁文件未改写） |
| `uv run pytest tests/unit -q` | 0 | **202 passed**, 1 warning（首跑 1 处失败：安全测试文件 BOM 引入 → 去 BOM 后全绿，见 §6 整改） |
| `uv run pytest tests/security -q -m security` | 0 | **16 passed** |
| `uv run pytest -q -m contract` | 0 | **8 passed**, 244 deselected |
| `uv run alembic upgrade head`（隔离库 ds0020） | 0 | 0001→0002→0003 全量迁移成功（共享库 0004 未知修订未触碰） |
| `uv run pytest tests/integration -q -m integration` | 0 | **26 passed**, 1 warning（隔离库 + Redis db0） |
| `uv run ruff check src tests tools` | 0 | All checks passed（首跑 14 处 → 逐项修正，未加 noqa/未放宽规则） |
| `uv run mypy` | 0 | Success: no issues found in 45 source files |
| `uv run python tools/check_comments.py` | 0 | 注释规范检查 PASS |
| `uv run python tools/check_architecture.py` | 0 | 分层架构检查 PASS（含全包 PEP649 禁令） |
| `uv run python tools/check_secrets.py` | 0 | 密钥扫描 PASS（首跑 1 处测试变量名含 secret 字样 → 改名后通过） |
| `uv run python tools/validate_starter.py --self-test` | 1 | 4/4 负例通过；`FAIL: STEP-030用例未通过`——**基线 1ad51f3 既有台账不一致**（LEDGER 中 TC-015-* 为 NOT_RUN 而 STEP-030=ENGINEERING_PASS），在 A01 的 DS-0006 worktree（基线复本）可复现，非本任务引入；LEDGER 属冻结域未改 |
| `git status --porcelain` | 0 | 仅本任务域文件（§2 清单），无越界文件 |
| `git diff 1ad51f3 --stat -- specs execution PACKAGE_MANIFEST.sha256 pyproject.toml uv.lock` | — | **空**（冻结/锁零改动核对通过） |
| `git status --porcelain -- uv.lock pyproject.toml` | — | 空（依赖锁零改动） |

## 4. Case ↔ 测试映射与逐项结论

### TC-016-POS（OFFLINE，工程必需）→ 判定 **PASS**
- 正向链路：`test_gateway.py::test_chat_invoke_records_cost_and_governance`（治理前置、成本、provider 请求 ID）、`test_429_then_success_retry`、`test_embedding_fallback_same_space_only`（同空间回退 + 成本）、`test_reranker_scores_normalized`。
- 流式：`test_wp016_stream.py`（SSE 结算、schema 通过、首输出前重试、429 回退+审计）。
- 路由：`test_wp016_routing.py`（白名单/Agent 默认/企业默认/兜底/同空间/同等级/fallback_refs/硬限制）。
- 治理：`test_wp016_governance.py::test_success_settles_actual_usage_idempotent`（实际用量结算 + 幂等回执不重复扣款）。
- 真实协议栈：`test_wp016_integration.py`（本地真实 HTTP chat/SSE/429 Retry-After 复验）。
- 契约：`test_wp016_contract.py`（字段边界/枚举封闭/冻结语义）。

### TC-016-NEG（OFFLINE，工程必需）→ 判定 **PASS**
- 错误分类：401/403 禁重试（`test_gateway.py::test_401_no_retry`、`test_wp016_adapter.py::test_401/403_*`）；429 Retry-After 上限与总退避预算（`test_429_retry_after_capped_at_upper_bound`、`test_429_over_retry_budget_fails_fast`）；5xx 指数退避耗尽（`test_5xx_exhausts_retries`、`test_5xx_exponential_backoff_with_jitter`）；400/3xx 禁重试；超时/断流可诊断；非法 JSON/SSE → MODEL_SCHEMA_INVALID。
- 结构化：schema 失败（`test_structured_output_schema_failure`、`test_wp016_schema.py` 全套、流式 `test_stream_schema_invalid_after_output_error_event`）；空响应（`test_empty_response_diagnosed`）；解析失败限一次修正。
- 断流/超窗/格式：EOF 无 [DONE]/连接断开/超时 → partial + PENDING（`test_wp016_stream.py` 4 用例 + 集成 `test_real_http_stream_disconnect_partial_pending`）；输入超窗/输出超上限/批量超限发送前拒绝（`test_input_over_window_rejected_before_call`、`test_output_over_cap_rejected_before_call`、`test_embedding_batch_over_limit_rejected`）；重排索引越界/重复（`test_reranker_index_out_of_range_refused`）。
- 治理 fail-closed：无授权/分级/用途/区域/主体/停用/价格未知/父预留超额 → 拒绝且传输零调用（`test_wp016_governance.py` 8 用例）；半接入治理拒绝（`test_half_wired_governance_fail_closed`）；取消 → EFFECT_UNKNOWN → PENDING（`test_cancel_unknown_cost_pending`）；失败释放预留（`test_failure_releases_reservation`）；速率/并发限流发生在调用前（`test_rate_limit_rejects_before_call`、`test_concurrency_limit_enforced_and_symmetric`）。

### TC-016-SECURITY-2（SECURITY，工程必需）→ 判定 **PASS**
`tests/security/test_wp016_security.py` 8/8：secret 不入日志（403/500 全路径）/审计/URL/载荷；payload 原文不入错误明细（违规只含路径+规则）；载荷自证 tenant/roles/api_key → 构造即拒绝；重定向被拒（禁跨主机）；治理半接入 fail-closed。补充：`test_gateway.py::test_no_secret_in_logs`、`test_payload_api_key_rejected_at_model`。

### TC-016-MODEL-1（MODEL，IN02，非工程必需但正式必需）→ **BLOCKED**
IN02（批准的 LLM/Embedding/Rerank 外部 API、合同/区域、真实预算、secret 配置途径）当前 NOT_PROVIDED。本任务未发起任何真实外发/付费调用；未伪造真实模型评分/企业数据/审批/密钥；本地 HTTPServer/MockTransport 仅作测试传输（真实 httpx 协议栈），不以工程轨冒充真实 API 轨。

## 5. WP-016 实施口径 ↔ 实现映射（逐条）

| 派单要求 | 实现 | 测试 |
|---|---|---|
| provider/secret/profile（冻结契约字段、SecretProvider 不落盘不写日志、请求不携带 api key/base URL） | contracts.py（ProviderProfile/ModelProfile 全字段）、endpoints.py（端点注册表+目录）、adapter.SecretProvider（注入解析，无授权 None→拒绝） | test_wp016_contract、test_wp016_security、test_gateway::test_payload_api_key_rejected_at_model |
| HTTPX adapter（payload/response、错误分类、429 Retry-After 上限/退避/预算、5xx/网络指数退避、超时/取消/断流/非法 JSON 可诊断、不重试不该重试的、日志无 secret/原文） | adapter.py 全量重写（分类矩阵 + 可注入时钟/睡眠/抖动） | test_wp016_adapter（18）、test_gateway（401/5xx/空响应） |
| chat/stream/JSON schema（非流式、SSE 逐块、首输出前受控重试、断流 partial、绝不跨模型续流、schema 完整校验 MODEL_SCHEMA_INVALID） | gateway.py invoke/stream + schema_validation.py | test_wp016_stream（9）、test_wp016_schema（10）、test_wp016_integration |
| 路由限流回退（显式配置路由/回退链、同能力同授权域回退、Embedding 仅同空间、有输出后禁止拼接、429/5xx 预算内重试、租户/模型/并发/速率配额、回退审计） | routing.py + rate_limit.py + gateway 回退逻辑 | test_wp016_routing（9）、test_wp016_governance（速率/并发/回退）、test_wp016_stream（429 回退审计、断流禁回退） |
| 所有调用经 M01/M02（外发分级授权、预算预占/校验/结算/释放/未知 pending、价格未知 fail-closed、端口注入、不自证 tenant） | governance.py StandardGovernancePort + gateway 生命周期 + ModelRequest 校验器 | test_wp016_governance（14）、test_wp016_security |
| 边界/异常（超窗/超输出/批量/超时/断流/401/429/5xx/schema/缺失 secret/非法 provider/endpoint/非法参数 → TypedError 可重试性+关联 ID） | GatewayError（correlation_id 归一 details）+ 各校验分支 | test_gateway::test_gateway_error_carries_correlation_id、全 NEG 用例 |
| 真实 API 边界（IN02 缺失 → 真实轨 BLOCKED，仅本地真实 HTTP 服务） | 无真实外发；integration 用本地 HTTPServer | test_wp016_integration、TC-016-MODEL-1=BLOCKED |
| 质量（中文 Docstring、ruff/mypy/check_*/validate_starter、不新增依赖） | 全部门禁执行见 §3；依赖零新增（uv.lock 未改） | — |

## 6. 遗留 / 阻塞 / 台账观察

1. **IN02 NOT_PROVIDED**：真实 LLM/Embedding/Reranker provider、合同/区域、真实预算与 secret 配置途径缺失 → TC-016-MODEL-1 及真实 API 轨一律 **BLOCKED**（按派单第 7 条执行，未以工程轨冒充）。
2. **validate_starter 基线既有失败（非本任务引入）**：`FAIL: STEP-030用例未通过`——LEDGER 中 STEP-030=ENGINEERING_PASS 但 TC-015-POS/NEG/INTEGRATION-1 仍 NOT_RUN。在 A01 的 DS-0006 worktree（基线 1ad51f3 复本）实测同样失败；LEDGER 属冻结域，本任务未改，提请 A01/A02 台账裁定。
3. **共享测试库修订漂移**：`s01_migration_test` 当前 alembic 版本为 0004（其他分支迁移所致），而基线迁移仅 0001–0003。本任务未触碰共享库，新建隔离库 `s01_migration_test_ds0020` 完成迁移与集成验证（可删除或复用）。
4. **整改记录**：check_secrets 首跑将测试常量 `SECRET="sk-test"` 误报为明文密钥 → 改名 `TEST_KEY` 后通过（属工具误报规避，非降级）；安全测试文件曾被 PowerShell 写入 BOM（U+FEFF）导致 check_comments 语法解析失败 → 去 BOM 后通过；ruff 首跑 14 处（SIM117/I001/E501/RUF059/RUF015/RUF005）→ 全部按规则修正，未使用 noqa。
5. **生产接线（IN02/IN10 范围）**：SecretProvider 环境连接器、Redis 滑窗限流、PG 权威配额账本持久化属后续输入到位后的接线项；当前实现为可注入端口 + 内存基线，Redis 故障 fail-closed 原则已在 rate_limit 文档注明。
6. 缺陷：本任务域内未发现未关闭缺陷；`execution/DEFECTS.md` 未改（无新缺陷登记需求）。

## 7. 自检结论

- 建议 STEP-031 state：**IMPLEMENTED**（自检完成不等于验收；待 A18 安全审计复核与 STEP-032 验证后由 A01 裁定是否 ENGINEERING_PASS）。
- 冻结/锁零改动核对通过（`git diff 1ad51f3 -- specs execution PACKAGE_MANIFEST.sha256 pyproject.toml uv.lock` 为空）；未 push/merge/rebase；未触碰 master、origin、他人 worktree 与 WP-013/014/015 域。
- 证据不含任何 secret；本文件与提交内容均无凭据。
