# DS-0010｜STEP-028 WP-014 数据分类与外发 · 验证

- 执行者：A16·DS 自动化测试
- 派发：A02·DS 项目管理（依 A01·DS 本轮补充指令；在 WP-014 实施成果 DS-0008 @ `5c843af` 之上派生）
- 复核角色：A04·DS 发布验收（交付后由 A01/A02 安排独立复核）
- 时间：2026-12-24（UTC+08:00）
- 结论先行：**建议 STEP-028 state = ENGINEERING_PASS**（5 个工程必需 Case 全部真实 PASS；unit/security/contract/integration 四轨全绿；静态门禁全 PASS；冻结文件零改动）。真实轨（IN01 真实身份 issuer / IN02 真实模型 provider / D3 专用脱敏+复核通道 / 真实外发联调）如实 **BLOCKED**，不冒充工程轨通过。自检通过不等于验收，最终由 A04 独立复核。

## 1. 环境指纹

| 项 | 值 |
|---|---|
| 基线 | `feat/ds-DS-0008-step-027-wp-014-impl` @ `5c843afeac7b5f243f448b2292d3d459dc489e66`（父 `c30eac98f2264aa935d48f1dfc065cd578ef7791`） |
| 工作分支 | `feat/ds-DS-0010-step-028-wp-014-verify`（自 `5c843af` 拉出，`git worktree add`） |
| worktree | `C:\Users\s\Doubao\chats\2026-12-22\new-chat\enterprise-agent-team\workspace\ds\A16-automation-qa\worktrees\DS-0010`（自建，未复用 DS-0004/DS-0005，未触碰 A13 的 DS-0008/DS-0009） |
| Python / uv | 3.14.5 / 0.11.20 |
| 测试栈 | pytest 9.2.0、ruff 0.17.8、mypy 2.5.0、alembic 1.20.1 |
| 真实环境 | PostgreSQL 16.14 `localhost:5432`（实测可达）；Redis `localhost:6379`（实测可达） |
| 隔离库 | `s01_migration_test`（`INDUSTRIAL_TEST_PG_URL`/`INDUSTRIAL_DATABASE_URL` 同指 5432；`INDUSTRIAL_TEST_REDIS_URL` 指向 db0） |

环境漂移说明（非产品缺陷）：仓库文档旧值 54329/6399 未监听，实测为 5432/6379（与 DS-0008 证据一致）。unit/security/contract 轨保持离线、**不设 PG 环境变量**（避免 `test_settings.py` 的 test 默认值断言误判）；仅 alembic 与 integration 轨设置集成环境变量。

## 2. 改动清单（全部为新增，未改任何既有文件）

| 路径 | 变更 | 轨 / 对应 Case |
|---|---|---|
| `tests/unit/test_wp014_verify.py` | 新增（29 个用例，独立常量 + 冻结时钟） | OFFLINE · TC-014-POS / TC-014-NEG |
| `tests/security/test_wp014_verify_security.py` | 新增（12 个用例，真实执行无 mock） | SECURITY · TC-014-SECURITY-1 / M01-EDGE |
| `tests/unit/test_wp014_contract.py` | 新增（6 个用例，`pytest.mark.contract`） | CONTRACT · M01-FUNC |
| `tests/integration/test_wp014_verify.py` | 新增（2 个用例，真实 PG 审计持久化） | INTEGRATION · M01-FUNC（真实 PG 审计） |
| `evidence/step-028-wp-014-verification.md` | 新增 | 本证据 |

未改 `src/**` 业务实现、`specs/**`、`execution/**`（含 LEDGER/HANDOFF）、`migrations/**`、`src/industrial_ai/contracts/**`、`pyproject.toml`、`uv.lock`、`tests/conftest.py`、`tests/integration/test_s02_platform.py`、`tests/**/test_wp013_*`、`tests/unit/test_security.py`、`tests/unit/test_wp013_identity.py`、`tests/security/test_wp013_security.py`、`tests/integration/test_wp013_identity.py`、`tests/**/test_wp015_*`、`tests/unit/test_budget.py`、`src/industrial_ai/platform/resources/**`。

## 3. 独立验证要点（对应冻结口径逐条，非复跑 A13 自测）

本轮为**独立验证**：在 `5c843af` 之上自建 worktree/分支，编写全新测试（不混写 A13 的 `test_egress.py`/`test_wp014_security.py`），对冻结检查点逐条拆为独立测试函数与断言。新增覆盖的**缺口/独立断言**包括（A13 自测未覆盖或未逐条拆断）：

1. **EgressGrant 全绑定补齐**：主体（subject_id）不匹配、分级上限（max_data_level）不足、授权目的地主机（grant.destination host）与请求主机不一致、多 grant 选择确定性/最小权限（窄 D1 授权不能覆盖 D2 数据）。
2. **审计最小信息**：放行审计仅记录归一化主机名，不存原文 URL/路径/查询串/secret；审计字段完整（租户/主体/动作/对象/原因/策略版本）。
3. **审计故障语义**：审计后端故障（`_BoomWriter` 注入）不吞业务拒绝；放行路径审计失败为 best-effort（可观察行为已固化，供 A04 复核，见 §7）。
4. **重定向畸形输入**：空链、畸形 URL（非 https 逐跳）拒绝（A13 未覆盖空链/畸形 URL）。
5. **can_view / can_egress 分离**：operator 角色仅 READ（can_view 放行），即便资源 ACL 声明 EGRESS 也不得走外发路径；admin 持 EGRESS 能力且 ACL 授权 EGRESS 才可外发。
6. **supervisor 绕权**：admin（supervisor）角色跨租户外发被租户隔离拒绝。
7. **失去授权服务**：无有效授权（授权服务不可用）时外发 fail-closed 拒绝，不降级放行。
8. **真实 PG 审计**：外发拒绝/放行审计事件脱敏入库、同租户可读、跨租户隔离、策略版本/归一化主机持久化。

确定性：所有带 `now` 的判定显式注入冻结时钟 `NOW = datetime(2026,12,24,12,0,tzinfo=UTC)`，不混用真实墙钟（DS-0004 教训）；集成测试数据用独立 `uuid4`，可跨轮重复。

## 4. Case ↔ 测试映射与逐 Case 判定

| Case | 轨 | 判定 | 覆盖测试（Docstring 以 Case ID 开头） |
|---|---|---|---|
| TC-014-POS | OFFLINE | **PASS** | `tests/unit/test_wp014_verify.py::test_pos_*`（D1/D2 仅持有效批准+授权放行、grant 目的地主机归一化、多 grant 确定性选择、审计最小信息、放行审计 best-effort）+ 复用 A13 `test_egress.py` 正向 |
| TC-014-NEG | OFFLINE | **PASS** | `tests/unit/test_wp014_verify.py::test_neg_*`（D4/D3、未批准分级、主体/分级上限/目的地/对象版本/用途/租户/策略版本绑定、过期、撤权重放、无授权、非 https/443、userinfo、IP/私网/回环、后缀相似、审计故障不吞拒绝）+ 重定向（跨主机/空链/畸形 URL/降级 http/未声明 allow_redirect） |
| TC-014-SECURITY-1 | SECURITY | **PASS** | `tests/security/test_wp014_verify_security.py::test_security_*`（secret 注入无泄漏[原因+审计+caplog]、非法域、过期审批、撤权重放、策略降级重放、拒绝/放行自动脱敏审计、审计故障不吞拒绝） |
| M01-FUNC | CONTRACT | **PASS** | `tests/unit/test_wp014_contract.py::test_contract_*`（D1~D4 枚举冻结、EgressGrant 全绑定字段+policy_revision≥1、EgressDecision 回传版本/grant、错误码可诊断、can_view/can_egress 分离、权限版本实时二次校验）+ `tests/integration/test_wp014_verify.py`（真实 PG 审计持久化/脱敏/租户隔离） |
| M01-EDGE | SECURITY | **PASS** | `tests/security/test_wp014_verify_security.py::test_edge_*`（伪造租户、supervisor 绕权、IP/私网/回环、重定向外发、失去授权服务 fail-closed） |

说明：M01-FUNC 场景中的「身份/issuer/audience/expiry/撤销」「租户/项目/资源/目的/角色/Agent/工具权限求交」属 WP-013（TC-013）检查点，由 DS-0004/DS-0005 覆盖，本轮不越界复验；本轮仅覆盖 WP-014 相关检查点（分级 D1~D4、审批绑定、policy 端口/权限版本二次校验、can_view/can_egress 分离、输出/历史/SSE/回填/下载/恢复/外部评测统一经 EgressPolicy 门禁的落点——真实 PG 审计）。

## 5. 命令与退出码（真实执行，脱敏摘录）

| 命令 | 退出码 | 结果摘录 |
|---|---:|---|
| `uv sync --frozen` | 0 | 建 `.venv`，Python 3.14.5（锁未改写） |
| `uv run alembic upgrade head` | 0 | `Context impl PostgresqlImpl`，`Will assume transactional DDL`（已在 head） |
| `uv run pytest tests/unit -q` | 0 | **180 passed**, 1 warning |
| `uv run pytest tests/security -q -m security` | 0 | **30 passed** |
| `uv run pytest -q -m contract` | 0 | **6 passed**, 227 deselected |
| `uv run pytest tests/integration -q -m integration` | 0 | **23 passed**, 1 warning |
| `uv run ruff check src tests tools` | 0 | `All checks passed!` |
| `uv run mypy` | 0 | `Success: no issues found in 40 source files` |
| `uv run python tools/check_comments.py` | 0 | `注释规范检查 PASS` |
| `uv run python tools/check_architecture.py` | 0 | `分层架构检查 PASS` |
| `uv run python tools/check_secrets.py` | 0 | `密钥扫描 PASS` |
| `uv run python tools/validate_starter.py --self-test` | 0 | Negative fixture checks: 4；Static package PASS（modules=27/phases=13/wp=78/steps=156/req=150/cases=368/gates=17） |
| `git status --porcelain` | 0 | 仅 4 个新测试文件（untracked），无 `.venv`/缓存 |
| `git diff 5c843af --stat -- specs execution PACKAGE_MANIFEST.sha256 pyproject.toml uv.lock` | 0 | **空**（冻结文件零改动） |

测试计数（新增）：unit 29 + security 12 + contract 6 + integration 2 = **49 个新用例**。全套总计：unit 180、security 30、contract 6、integration 23。

## 6. 缺陷 / 观察 / BLOCKED

1. **D3 专用脱敏+复核通道**（BLOCKED）：05 契约要求 D3 仅经「企业审批本地确定性脱敏+复核」专用通道外发；该通道**未实现**，本轮按冻结口径 fail-closed 拒绝（`DATA_RESTRICTED`，`test_neg_d3_default_denied` 断言「fail-closed」字样），**不把「D3 全拒」冒充专用通道通过**。
2. **IN01（真实 Java 身份 issuer）/ IN02（真实模型 provider）等全部 `NOT_PROVIDED`**（BLOCKED）：涉及真实外发、真实企业审批、真实 provider、真实客户数据的联调一律 BLOCKED。本轮仅用虚构 host/本地 fixture，未发真实外网请求、未伪造企业审批/数据/方法/评分。
3. **观察项（非 WP-014，不修改）**：`tests/integration/test_redis_broker.py::test_redis_unreachable_marks_failure_with_backoff`（WP-010）使用固定 `event_id="evt-dead-1"` 且不清理表，跨轮运行存在非幂等碰撞。首轮实测因 DS-0008 遗留状态触发 `NoResultFound`/`UniqueViolation`；随套件自带 `_clean_tables`（TRUNCATE）自愈，连续两轮复跑均为 **23 passed**。属既有测试可重跑性观察，非本 WP 缺陷，且在 DS-0010 禁止改动范围内，如实上报 A02/A13。
4. **核对项（供 A04）**：放行路径审计失败为 best-effort（`suppress` 隔离审计异常），**不 fail-closed**。冻结口径（05）要求「审计关键写 PG 同事务」，未明确要求「放行路径审计失败即 fail-closed」；拒绝路径已证明审计失败不吞拒绝。该可观察行为已固化于 `test_pos_allow_audit_failure_best_effort`，供 A04 复核是否需要在仓储层收紧放行路径审计失败语义。

## 7. 冻结文件零改动核对

`git diff 5c843af --stat -- specs execution PACKAGE_MANIFEST.sha256 pyproject.toml uv.lock` 输出为空（含 `uv.lock`）；`git status --porcelain` 仅 4 个新测试文件。`specs/**`、`execution/EXECUTION_GRAPH.json`、`REQUIREMENTS.json`、`TEST_CASES.json`、`phases/**`、`PACKAGE_MANIFEST.sha256`、`LEDGER.json`、`HANDOFF.md`、`migrations/**`、`src/industrial_ai/contracts/**`、`tests/conftest.py` 均未改动；未 merge/push/rebase、未动 `master`、未改 `origin` 配置。

## 8. 自检结论

WP-014 独立验证完成：5 个工程必需 Case 真实 PASS（49 个新用例 + 复用既有，四轨全绿），静态门禁全 PASS，冻结文件零改动；审计注入、策略版本绑定、端点白名单/重定向边界、can_view/can_egress 分离、无 secret 日志（原因+审计+caplog 三重断言）均已独立验证。真实轨（IN01/IN02）、D3 专用通道、真实外发联调按 BLOCKED 如实记录。**自检通过，建议 STEP-028 = ENGINEERING_PASS**；最终由 A04 独立复核，台账（LEDGER/HANDOFF）由 A02 建议、A01 裁定写入。
