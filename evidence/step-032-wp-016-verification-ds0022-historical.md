> **历史存档（仅作 DS-0022 基线 19d8646/986297e 的旧证据保留，不是本轮 DS-0026 结论）**：
> 本文件由 A16 DS-0026 分支从 DS-0022 提交 `986297e` 原样移植，仅改文件名并加本历史说明。
> 旧结论针对 WP-016 初版（无 WP-014/015 已验收代码、无 ff9d8eb 整改）；本轮合并树
> `b3d1171` 的最新复验结论、测试适配与 F6 缺陷见 `evidence/step-032-wp-016-verification.md`。

# DS-0022｜STEP-032 WP-016 网关与 LLM 验证（A16 独立复验）

- 执行者：A16·DS 自动化测试
- 派发：A02·DS 项目管理（依 A01·DS 本轮补充指令）
- 时间：2026-12-25（UTC+08:00）
- 结论先行：**WP-016 网关的工程必需验证 Case（TC-016-POS/NEG/SECURITY-2）经 A16 独立编写并真实运行的验证测试全部 PASS；TC-016-MODEL-1 因 IN02=NOT_PROVIDED 判 BLOCKED；另发现并复核 §二 基线异常（M01/M02 版本、台账 TC-015、共享库 0004），如实记录并给出建议。建议 STEP-032 state=ENGINEERING_PASS（最终由 A04 独立复核、A01 裁定）。**

## 1. 环境指纹

| 项 | 值 |
|---|---|
| 基线（实施分支） | `feat/ds-DS-0020-step-031-wp-016-impl` @ `19d8646fa6a9ddc3903a827737f766f205c12bcc`（父 `1ad51f3e510910d4eff94ce1f4b8d8d5d88f255d`） |
| 验证分支 | `feat/ds-DS-0022-step-032-wp-016-verify`（自 19d8646 拉出，未 merge/push/rebase） |
| worktree | `…/ds/A16-automation-qa/worktrees/DS-0022`（自建，未触碰 A09/A13/A18 或他人 worktree） |
| Python / uv | 3.14.5 / 0.11.20 |
| 测试栈 | pytest 9.2.0、ruff 0.17.8、mypy 2.5.0、alembic 1.20.1 |
| 真实环境 | PostgreSQL 16.14 `localhost:5432`（可达）；Redis `localhost:6379/0`（PONG） |
| 隔离库 | `s01_migration_test_ds0020`（alembic 版本 0003=本树 head；**未触碰共享库 `s01_migration_test`（未知 0004）**） |
| 执行环境 | 首次 `uv sync --frozen`（建 .venv，uv.lock 未改写）；日常 `UV_NO_SYNC=1`、`PYTHONUTF8=1`；unit/security/contract 不设 PG/Redis 变量，仅 alembic/integration 设置 |

## 2. 改动清单（全部为 A16 新增，未改任何既有文件）

| 路径 | 变更 |
|---|---|
| `tests/unit/_wp016_verify_helpers.py` | 新：独立装配器（M01 EgressPolicy/AuditWriter + M02 BudgetService/PriceRegistry + 目录/限流/治理端口全注入；固定时钟 + 注入 sleep/jitter + 显式调用计数器） |
| `tests/unit/test_wp016_verify_gateway.py` | 新：14 用例（M01/M02 生命周期、路由/回退/硬限制、Embedding 同空间、边界、限流对称） |
| `tests/unit/test_wp016_verify_adapter.py` | 新：9 用例（401/403/400/3xx 禁重试、429 上限/预算、5xx 指数退避、网络/超时、非法 JSON、secret 仅入 Authorization 头） |
| `tests/security/test_wp016_verify_security.py` | 新：7 用例（secret 不泄、自证字段拒、重定向拒、半接入 fail-closed、schema 无值泄、拒绝无原文泄） |
| `tests/contract/test_wp016_verify_contract.py` | 新：9 用例（schema 校验器全关键字、provider/secret/profile 边界、请求冻结、错误可重试性+关联 ID） |
| `tests/integration/test_wp016_verify_integration.py` | 新：5 用例（真实本地 HTTP：往返结算、SSE、429、断流 partial、无授权零连接） |
| `evidence/step-032-wp-016-verification.md` | 新：本证据 |

未改 `src/**`、`migrations/**`、`specs/**`、`execution/**`（含 LEDGER/HANDOFF/EXECUTION_GRAPH/TEST_CASES）、`PACKAGE_MANIFEST.sha256`、`pyproject.toml`、`uv.lock`、`tests/conftest.py`，以及 A09 的 `test_gateway.py`/`test_wp016_*.py`/`_wp016_helpers.py` 与其他 WP（013/014/015）测试。

## 3. Case ↔ 测试映射（A16 新增独立验证测试）

| Case | 轨 | 新增独立测试（本文件） |
|---|---|---|
| TC-016-POS | OFFLINE | `test_wp016_verify_gateway.py`（success_full_lifecycle / fallback_same_level / embedding_same_space / quota_release_symmetric）；`test_wp016_verify_integration.py`（chat_through_m01_m02 / sse / 429_retry） |
| TC-016-NEG | OFFLINE | `test_wp016_verify_gateway.py`（egress_denied_zero_transport / price_unknown / provider_failure_release / cancel_pending / no_fallback_on_auth / explicit_whitelist_denied / input_over_window / schema_no_value_leak / rate_limit / region_fail_closed）；`test_wp016_verify_adapter.py`（全部 9）；`test_wp016_verify_integration.py`（disconnect_partial_pending / egress_denied_zero_connections） |
| TC-016-SECURITY-2 | SECURITY | `test_wp016_verify_security.py`（全部 7，`pytest.mark.security` 真实安全轨） |
| TC-016-MODEL-1 | MODEL | **BLOCKED**（IN02=NOT_PROVIDED，无真实 provider/模型/审批，禁止以工程轨/mock 冒充 MODEL 轨） |

## 4. 逐 Case 候选判定

### TC-016-POS（OFFLINE，工程必需）→ **PASS**
正向链路独立断言（期望值取自冻结契约）：成功调用完整走 M01 外发判定 → M02 预占 → 调用 → 实际用量结算 → 审计放行；传输恰好一次（无重复计费）；账本 settled；回退同能力同授权等级、Embedding 仅同已验证空间；并发配额释放与占用严格对称。

### TC-016-NEG（OFFLINE，工程必需）→ **PASS**
反例与故障独立断言：无授权零传输、价格未知 PRICE_UNKNOWN 拒绝、提供商 5xx 重试耗尽后预留释放、取消 EFFECT_UNKNOWN→PENDING、401/403/400/3xx 禁重试、429 Retry-After 上限与退避预算耗尽、5xx 指数退避、网络/超时可诊断、非法 JSON→MODEL_SCHEMA_INVALID、结构化 schema 失败不泄值、输入超窗/批量超限发送前拒绝、速率限流调用前发生、区域未批准 fail-closed；异常/未满足条件均返回明确可诊断失败或阻塞，不产生假成功。

### TC-016-SECURITY-2（SECURITY，工程必需）→ **PASS**
真实安全轨（`pytest.mark.security`）独立断言：secret 不入日志/异常/审计/URL/载荷（仅 Authorization 头）、载荷自证字段构造即拒、重定向拒（禁跨主机）、治理半接入 fail-closed、schema 违规明细只含路径+规则（无值/无原文）。

### TC-016-MODEL-1（MODEL，IN02，非工程必需但正式必需）→ **BLOCKED**
IN02=NOT_PROVIDED：无批准的 LLM/Embedding/Reranker 外部 API、合同/区域、真实预算与 secret 配置途径。本任务未发起任何真实外发/付费调用；未伪造真实 provider/模型/评分/企业数据/审批；本地 HTTPServer/MockTransport 仅作协议传输，不以工程轨冒充真实 API 轨。

## 5. 命令与退出码（真实执行）

| 命令 | 退出码 | 结果 |
|---|---:|---|
| `uv sync --frozen` | 0 | 建 .venv（uv.lock/pyproject.toml 未改写） |
| `uv run alembic upgrade head`（隔离库 ds0020） | 0 | 本树仅 0001–0003，head=0003（共享库 0004 未触碰） |
| `uv run pytest tests/unit -q` | 0 | **225 passed**（基线 202 + 新增 23） |
| `uv run pytest tests/security -q -m security` | 0 | **23 passed**（基线 16 + 新增 7；含 1 例 A09 既有 flaky 断言，见 §6 缺陷 2） |
| `uv run pytest -q -m contract` | 0 | **17 passed**, 279 deselected（基线 8 + 新增 9） |
| `uv run pytest tests/integration -q -m integration` | 0 | **31 passed**（基线 26 + 新增 5，40.30s，隔离库 + Redis db0） |
| `uv run ruff check src tests tools` | 0 | All checks passed（新增测试按规则修正，未用 noqa） |
| `uv run mypy` | 0 | Success: no issues found in 45 source files |
| `uv run python tools/check_comments.py` | 0 | 注释规范检查 PASS |
| `uv run python tools/check_architecture.py` | 0 | 分层架构检查 PASS（含全包 PEP649 禁令） |
| `uv run python tools/check_secrets.py` | 0 | 密钥扫描 PASS（测试密钥统一以 `TEST_KEY` 注入引用，无明文赋值） |
| `uv run python tools/validate_starter.py --self-test` | 1 | 4 负例通过；`FAIL: STEP-030用例未通过`——**基线 1ad51f3 既有台账不一致**（见 §8），非本任务引入，LEDGER 属冻结域未改 |
| `git status --porcelain` | 0 | 仅本任务 6 个新增文件，无越界文件 |
| `git diff 19d8646 --stat -- specs execution PACKAGE_MANIFEST.sha256 pyproject.toml uv.lock` | — | **空**（冻结/锁零改动核对通过） |

## 6. 缺陷清单

1. **本任务域内未发现 WP-016 网关实现的关闭缺陷**；未改 `execution/DEFECTS.md`。工程必需 Case 全部通过；唯一非工程必需阻塞为 TC-016-MODEL-1（IN02）。
2. **（既有测试质量问题，非实现缺陷，交 A03/A15 治理）**：A09 的 `tests/security/test_wp016_security.py::test_payload_content_absent_from_error_details` 断言 `"42" not in problem_text` 对 `to_problem()` 全文判断，但全文含 `correlation_id`（随机 UUID）；当 UUID 恰好含子串 "42" 时该用例**间歇性误判 FAIL**（A16 实测 4 连跑出现 2 次失败，traceback 显示失败原因为 UUID 片段 `d36d-3d68-42c0-…`）。这是**断言过宽的假阳性**，非 WP-016 实现缺陷（实现正确未泄值，误判命中来自随机关联 ID）。A16 依"不改 A09 原测试"约束未修复，仅记录上报；A16 自建验证测试已改用"排除 correlation_id 后仅校验 schema 违规明细"的稳健断言，确定性通过（5/5）。

## 7. BLOCKED

1. **TC-016-MODEL-1（IN02 NOT_PROVIDED）**：真实 LLM/Embedding/Reranker provider、合同/区域、真实预算与 secret 配置途径缺失 → 真实 API 轨（MODEL）一律 BLOCKED，按派单禁止以工程轨/mock 冒充。
2. 基线异常评估见 §8（M01/M02 版本缺口、台账、共享库）——记录为既有问题，不自行修。

## 8. §二 基线异常复核实据与建议（A16 一手复核）

### 8.1 WP-014/015 验收分支变更未进 1ad51f3/19d8646（**确认属实**）
一手复核（merge-base 全部回落 c30eac9，均为非祖先）：
- `git merge-base 19d8646 5c843af` → `c30eac9…`；`e7fc54d`/`b0c3064`/`222fb11` 同。
- `git ls-tree 222fb11 -- src/industrial_ai/platform/resources` 含 `ledger.py`、`quota.py`；`migrations/versions` 含 `0004_authoritative_resources_m02.py`。
- `git ls-tree 19d8646 -- src/industrial_ai/platform/resources` **仅** `budget.py`/`contracts.py`/`__init__.py`；`migrations/versions` **仅** 0001–0003；`ledger.py`/`quota.py`/`0004_authoritative_resources_m02.py` 在 19d8646 **不存在**。

**结论**：A09 的 WP-016 治理（`governance.py` StandardGovernancePort）以端口注入方式接入 M01（`EgressPolicy`/`AuditWriter`）与 M02（`BudgetService`/`PriceRegistry`），但这些对象是本树内的**旧版内存实现**（`resources/budget.py` 内存账本、`security/audit.py` 内存审计、`security/egress.py`），**缺少已验收的审计/外发/逐预留 PG 权威持久化行为**（`ledger.py`/`quota.py`/迁移 0004）。

**对"所有调用经 M01/M02"核验的影响**：A16 独立测试已证明网关行为层面"所有调用经 M01/M02 端口"成立（成功结算/失败释放/取消 PENDING/无授权零调用/半接入 fail-closed，全部经注入端口，见 §4）。但网关接入的是**未含权威持久化的旧版 M02**，端到端的"审计/外发/逐预留 PG 持久化"在本基线无法验证。此缺口源自基线树缺 WP-014/015 验收分支变更，**非 WP-016 网关代码缺陷**（网关正确使用注入端口且 fail-closed）。

**建议（交 A01/A02）**：先 merge/cherry-pick 已验收的 WP-014/015 分支（如 `222fb11`）到后续集成基线，再复验 WP-016 治理对已验收 M02（ledger/quota）的对接；在此之前，不得宣称"所有调用经已验收 M01/M02 权威持久化"。

### 8.2 台账 STEP-030=ENGINEERING_PASS 但 TC-015-* NOT_RUN（**确认属实**）
一手复核 `LEDGER.json`：STEP-030 state=`ENGINEERING_PASS`（line 238），而 TC-015-POS/NEG/INTEGRATION-1 均 `NOT_RUN`（line 1334–1354）。`validate_starter --self-test` 复现 `FAIL: STEP-030用例未通过`（exit 1）。属 A01 台账回填缺漏，**非 A09/WP-016 引入**；本任务未改 LEDGER，且未据此误判 WP-016 单测失败。

**建议**：A02 建议、A01 裁定回填 TC-015 状态（已验收 commit 222fb11）。

### 8.3 共享库 s01_migration_test 未知修订 0004（**确认属实**）
共享库 `s01_migration_test` 存在；A16 全程未触碰，改用隔离库 `s01_migration_test_ds0020`（alembic head=0003）完成迁移与集成复验。

## 9. 冻结/锁零改动核对

- `git diff 19d8646 --stat -- specs execution PACKAGE_MANIFEST.sha256 pyproject.toml uv.lock` 为空。
- `git status --porcelain -- uv.lock pyproject.toml` 为空。
- 未 push/merge/rebase，未动 master/origin，未触碰他人 worktree 与 WP-013/014/015 域。

## 10. 自检结论与建议

- 建议 STEP-032 state：**ENGINEERING_PASS**（工程必需 Case TC-016-POS/NEG/SECURITY-2 经 A16 独立验证全部 PASS；TC-016-MODEL-1=BLOCKED 属正式轨缺 IN02，非工程必需）。复验 != 验收，最终由 A04 独立复核、A01 裁定。
- 阻断性集成缺口（§8.1）属基线树缺 WP-014/015 验收变更，建议 A01 排入集成基线 reconcile，不因此误判 WP-016 网关代码 FAIL。
- 本证据不含任何 secret；提交内容无凭据。

（提交 SHA 见回执。）
