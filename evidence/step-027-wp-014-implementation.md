# DS-0008｜STEP-027 WP-014 数据分类与外发 · 实施

- 执行者：A13·DS Python 开发
- 派发：A02·DS 项目管理（依 A01·DS 本轮补充指令；与 DS-0009 同批并行）
- 时间：2026-12-24（UTC+08:00）
- 结论先行：**STEP-027 建议 state = IMPLEMENTED**（WP-014 实现 + 测试 + 证据完成；unit/security/integration 三门禁全绿；静态门禁全 PASS）。自检不等于验收，最终由 A18 安全审计复核、A01 裁定（本轮不写 LEDGER/HANDOFF）。

## 1. 环境指纹

| 项 | 值 |
|---|---|
| 基线 | `feat/ds-DS-0006-ledger-backfill` @ `c30eac98f2264aa935d48f1dfc065cd578ef7791`（HEAD 已含 STEP-026 ENGINEERING_PASS） |
| 工作分支 | `feat/ds-DS-0008-step-027-wp-014-impl`（自 `c30eac9` 拉出，`git worktree add`） |
| worktree | `C:\Users\s\Doubao\chats\2026-12-22\new-chat\enterprise-agent-team\workspace\ds\A13-python\worktrees\DS-0008`（自建，未复用 DS-0005/DS-0009） |
| Python / uv | 3.14.5 / 0.11.20 |
| 测试栈 | pytest 9.2.0、ruff 0.17.8、mypy 2.5.0、alembic 1.20.1 |
| DB 栈 | SQLAlchemy 2.1.10、psycopg 3.3.10、redis(客户端) 8.2.1 |
| 真实环境 | PostgreSQL 16.14 `localhost:5432`（实测可达）；Redis `localhost:6379`（实测可达） |
| 隔离库 | `s01_migration_test`（`INDUSTRIAL_TEST_PG_URL`/`INDUSTRIAL_DATABASE_URL` 同指；`INDUSTRIAL_TEST_REDIS_URL` 指向 db0） |

环境漂移说明（非产品缺陷）：仓库文档旧值 54329/6399 未监听，实测为 5432/6379。执行统一设 `UV_NO_SYNC=1`、`PYTHONUTF8=1`。

## 2. 改动清单

| 路径 | 变更 | 归属轨 / 对应 Case |
|---|---|---|
| `src/industrial_ai/platform/security/egress.py` | 强化（审计注入、策略版本绑定、目的地/重定向边界） | WP-014 实现 · TC-014 / M01-FUNC / M01-EDGE |
| `src/industrial_ai/platform/security/contracts.py` | `EgressDecision` 增 `policy_revision` 字段 | WP-014 契约 · M01-FUNC |
| `tests/unit/test_egress.py` | 强化 + 新增（冻结时钟注入） | OFFLINE · TC-014-POS / TC-014-NEG |
| `tests/security/test_wp014_security.py` | 新增 | SECURITY · TC-014-SECURITY-1 / M01-EDGE |
| `evidence/step-027-wp-014-implementation.md` | 新增 | 本证据 |

未改 `specs/**`、`execution/**`（含 LEDGER/HANDOFF）、`migrations/**`、`src/industrial_ai/contracts/**`、`pyproject.toml`、`uv.lock`、`tests/conftest.py`、`tests/integration/test_s02_platform.py`、`tests/**/test_wp013_*.py`、`tests/**/test_wp015_*.py`、`src/industrial_ai/platform/model_gateway/**`、`platform/releases/**`、`platform/resources/**`。

## 3. 实现要点（对应冻结口径逐条）

1. **D1–D4 分级语义**：D4 一律禁止（`DATA_RESTRICTED`）；D3 默认禁止（专用脱敏+复核通道未实现，fail-closed，不假成功）；分级未入 `approved_data_levels` 拒绝；D1/D2 持有效授权放行。
2. **EgressGrant 绑定**：对象版本/用途/目的地（归一化主机）/分级上限/有效期/租户/主体/**策略版本**全匹配；`policy_revision` 不一致（撤权/降级后旧授权）拒绝；过期拒绝；仓储不再加载该授权即重放拒绝。
3. **端点白名单/重定向**：仅 https（TLS）；显式非 443 端口拒绝；userinfo（凭据）拒绝；IP 直连/私网/回环/rebinding 拒绝（`ipaddress` 判定）；主机名归一化（小写+去尾点）；`allow_redirect` 语义落实（仅 `True` 主机可作为重定向目标），重定向逐跳 https/端口/白名单校验，跨主机外发与降级 http 拒绝。
4. **审计与脱敏**：`EgressPolicy`/`RedirectGuard` 增可注入 `AuditWriter` 端口（对齐 WP-013 模式），拒绝与放行均 `record`（best-effort，审计失败不吞拒绝）；审计 details 仅含归一化主机名（不记原文 URL/凭据），复用 `bootstrap.logging.sanitize` 脱敏真源。修复了 WP-013 证据 §5 相邻观察：`egress.py` docstring 声称经 AuditWriter 记录但代码未调用——现已落地。
5. **无 secret 日志**：拒绝原因/审计 details 不携带原文/凭据/token；测试注入 secret 到 userinfo 后断言原因与审计均不泄漏。
6. **测试确定性**：所有带 `now` 的策略/重定向判定显式注入冻结 `NOW`（`datetime(2026,12,24,12,0,tzinfo=UTC)`），不混用真实墙钟。

## 4. 命令与退出码（真实执行）

| 命令 | 退出码 | 结果 |
|---|---:|---|
| `uv sync --frozen` | 0 | 建 `.venv`，装 93 包，Python 3.14.5（锁未改写） |
| `uv run alembic upgrade head` | 0 | 已在 head（PostgresqlImpl，事务 DDL） |
| `uv run pytest tests/unit -q` | 0 | **145 passed**, 1 warning |
| `uv run pytest tests/security -q -m security` | 0 | **18 passed** |
| `uv run pytest tests/integration -q -m integration` | 0 | **21 passed**, 1 warning |
| `uv run pytest -q`（默认非 integration） | 0 | **163 passed, 21 deselected**, 1 warning |
| `uv run ruff check src tests tools` | 0 | 首跑 1 处 F401（未用 import）→ 修正后 All checks passed |
| `uv run mypy` | 0 | 40 source files，0 issues |
| `uv run python tools/check_comments.py` | 0 | PASS |
| `uv run python tools/check_architecture.py` | 0 | PASS |
| `uv run python tools/check_secrets.py` | 0 | 首跑 2 处（`secret =` 变量赋值）→ 改名/改造后 PASS |
| `uv run python tools/validate_starter.py --self-test` | 0 | Negative fixture checks: 4；Static package PASS（modules=27/phases=13/wp=78/steps=156/req=150/cases=368/gates=17） |
| `git status --porcelain` | 0 | 仅 4 改动 + 1 新测试 + 1 新证据（无 `.venv`/缓存） |
| `git diff c30eac9 --stat -- specs execution PACKAGE_MANIFEST.sha256 pyproject.toml uv.lock` | 0 | **空**（含 `uv.lock` 零改动） |

测试总数：**145（unit）+ 18（security）+ 21（integration）= 184**；其中非 integration 163 + integration 21。

## 5. Case ↔ 测试映射与逐项结论

### TC-014-POS（OFFLINE，工程必需）→ PASS
`tests/unit/test_egress.py` 正向：D2 持授权放行（携 `policy_revision`）、D1 持授权放行、主机名大小写/尾点归一化放行、白名单内重定向（至 `allow_redirect=True` 目标）放行。

### TC-014-NEG（OFFLINE，工程必需）→ PASS
`tests/unit/test_egress.py` 反例：D3/D4 禁止、未批准分级、无授权、过期授权、对象版本不匹配、用途不匹配、**策略版本不匹配（降级）**、**撤权后重放**、非白名单域、非 https、显式非 443 端口、IP/私网/回环、后缀相似错配域——逐项独立断言拒绝，错误码可诊断。

### TC-014-SECURITY-1（SECURITY，工程必需）→ PASS
`tests/security/test_wp014_security.py`（真实执行，无 mock）：D3/D4 fail-closed 且错误码可诊断；secret 注入 userinfo 拒绝且原因/审计不泄漏；非法域拒绝；过期审批拒绝；撤权后重放拒绝；策略降级旧授权重放拒绝；IP/私网/rebinding 拒绝；重定向外发（跨主机/未声明 allow_redirect/降级 http）逐项拒绝；拒绝与放行自动审计且脱敏无 secret。

### M01-FUNC（CONTRACT，工程必需）→ PASS
契约对象 `EgressGrant`（绑定字段）与 `EgressDecision`（含 `policy_revision`）满足 M01-R01：D1/D2/D3/D4 语义、审批绑定对象版本/用途/目的地/有效期、策略版本二次校验、状态与权威归属正确（`tests/unit/test_egress.py` + `test_contracts.py` 全绿）。

### M01-EDGE（SECURITY，工程必需）→ PASS
`tests/security/test_wp014_security.py` 逐项反例：伪造租户（他租户授权不越界）、重定向外发、撤权后重放、策略降级重放、IP/私网/rebinding、secret 注入，均记录脱敏审计，禁止以一个子断言覆盖其余分支（每项独立测试函数）。

## 6. 缺陷 / BLOCKED

1. **D3 专用脱敏+复核通道**：05 契约要求 D3 仅经「企业审批本地确定性脱敏+复核」专用通道外发；本轮**未实现**该通道，按冻结口径 fail-closed 拒绝（不假成功）。真实企业审批缺失（见下），该能力标 **BLOCKED**。
2. **IN01（真实 Java 身份 issuer）/ IN02（真实模型 provider）等全部 `NOT_PROVIDED`**：涉及真实外发、真实企业审批、真实 provider、真实客户数据的联调一律 **BLOCKED**。本轮只用虚构 host/本地 fixture，未发真实外网请求、未伪造企业审批/数据/方法/评分。
3. 无其他已知实现缺陷；本轮未发现共享文件冲突（与 DS-0009 域互斥，未改 `resources/**`/`test_budget.py`/`test_wp015_*.py`）。

## 7. 冻结文件零改动核对

`git diff c30eac9 --stat -- specs execution PACKAGE_MANIFEST.sha256 pyproject.toml uv.lock` 输出为空（含 `uv.lock`）；`git status --porcelain` 仅本任务 4 个代码/测试文件与 1 个证据文件。`specs/**`、`execution/EXECUTION_GRAPH.json`、`REQUIREMENTS.json`、`TEST_CASES.json`、`phases/**`、`PACKAGE_MANIFEST.sha256`、`LEDGER.json`、`HANDOFF.md`、`migrations/**`、`src/industrial_ai/contracts/**`、`tests/conftest.py` 均未改动。

## 8. 自检结论

WP-014 实现与测试完成，unit/security/integration 三门禁与全部静态门禁真实通过（184 项测试全绿）；审计注入、策略版本绑定、端点白名单/重定向边界、无 secret 日志均已落地并测试；真实轨（IN01/IN02）与 D3 专用通道按 BLOCKED 如实记录。**自检通过，STEP-027 建议 IMPLEMENTED**；最终由 A18 安全审计复核、A01 裁定是否 ENGINEERING_PASS（本轮不写 LEDGER/HANDOFF）。
