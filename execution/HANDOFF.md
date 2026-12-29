# Python 开发交接（2026-12-29）

## S03 任务运行与检查点工程通过

- 本轮代码 6e3139e、证据提交 0606a88。参见 [WP-020 报告](../evidence/20261229-s03-6e3139e/report.md)、[逐例记录](../evidence/20261229-s03-6e3139e/results.json)和 [WP-019 报告](../evidence/20261229-s03-36442f3/report.md)。本次共 1387 项测试通过，无失败和跳过，已复验迁移、Outbox、联合发布与注册表。
- STEP-001 至 STEP-040 工程通过。64 项 Case 通过，3 项阻塞，301 项未运行。S03 还需 WP-021 至 WP-024。注册表九个操作和八项任务查询控制使用服务端提供的可信凭据解析器。任务创建仅供上游已授权服务调用，排队不代表实际执行。
- 下一项为 STEP-041（WP-021），前置 STEP-040、020 已满足。领取、过期租约、晚到回执、取消、未知副作用和故障恢复需在 STEP-042 验证 TC-021-POS、TC-021-NEG、TC-021-RECOVERY-1、X-FENCE-LATE、X-EFFECT-UNKNOWN。需复验任务和投递，后续 SSE 属于 WP-023。
- IN01 缺失阻塞 TC-013-E2E-3，IN02 缺失阻塞 TC-016-MODEL-1 及 TC-017-MODEL-1。尚无客户数据、外发、试点或生产授权。远程 CI 与在线漏洞查询未执行。

## 前一轮 S02 记录

- 本轮复验基线为 `97d412a`，验证代码为 `a4fd64b`，证据提交为 `4ce1095`。详见[逐例报告](../evidence/20261229-s02-a4fd64b/report.md)和[实际命令、测试节点、失败记录与摘要](../evidence/20261229-s02-a4fd64b/results.json)。
- [执行台账](LEDGER.json) 中 STEP-001 至 STEP-036 均为 ENGINEERING_PASS，G-S00-E、G-S01-E、G-S02-E 通过。S01 工程必需 15/15，S02 工程必需 28/28。368 项 Case 中 56 项 PASS、3 项 BLOCKED、309 项 NOT_RUN。尚无正式技术准入、试点或生产批准。
- 本轮重开调度、工程检查、测试环境、身份及联合发布相关用例。DEF-005 至 DEF-009 已复测关闭，历史 DEF-001、003、004 仍关闭。DEF-002 为冻结清单重复引用，保留原登记。见[缺陷与复测](DEFECTS.md)。
- S02 含身份与委派、外发控制、预算结算、LLM、Embedding 与重排网关、配置和联合发布。M04 在运行版本固定后仍复核依赖与实时权限，审计随事务提交。模型真实调用未获授权。开发知识库仅在本机按开关启用，使用虚构原文抽取，未覆盖 S06/S07 正式知识加工与问答。

## 复测命令

验证机使用 Windows、Python 3.14.5、PostgreSQL 16.14、Redis 5.0.14.1。以下命令在项目根目录的锁定虚拟环境运行。仅在独占可清空的本地测试库和专用 Redis 执行集成测试，先确认 `INDUSTRIAL_DATABASE_URL` 与 `INDUSTRIAL_TEST_PG_URL` 指向同一隔离测试库，`INDUSTRIAL_TEST_REDIS_URL` 使用专用实例的 0 号库。完整集成测试会回退迁移、清空 Redis 并断开测试连接。

```powershell
.\.venv\Scripts\python.exe -X utf8 tools/validate_starter.py --self-test
.\.venv\Scripts\python.exe -X utf8 tools/check_evidence.py
.\.venv\Scripts\python.exe -m alembic upgrade head
.\.venv\Scripts\python.exe -m pytest -o "addopts=-ra --strict-markers" tests/unit tests/security tests/contract tests/integration/kb_slice -q
.\.venv\Scripts\python.exe -m pytest -o "addopts=-ra --strict-markers" tests/integration --ignore=tests/integration/kb_slice -q
```

在 `a4fd64b` 复验时，前一组 1033 项、后一组 146 项通过，失败与跳过均为 0。覆盖率、构建、静态门禁和 0006 往返迁移的实际命令与退出码见上方归档。ORM 模块继续使用 Python 3.14 原生注解，冻结规格和执行图不随代码格式化。

## README 文档更新（基于 f2b6a8d）
- 补充系统架构、技术栈、Agent、Skill、RAG 和本地探针示例。仅更新 README 的冻结摘要并固定 LF。未修改规格、执行图和验收结论。
- 使用已有 Python 3.14.5 环境复测。按 README 快速开始运行静态自检和探针测试（4 项通过），本机 /healthz 与 /readyz 均返回 200。无需外发或真实模型。
- 台账下一步仍为 STEP-025，接续前核对工作区已有 S02 改动。外部输入阻塞范围不变。
- README 改用 docs/diagrams/ 下的四张 PNG，保留同名 SVG 源图。后续修改架构图时同步导出 PNG。已检查本地链接、SVG 结构和 PNG 预览，工程状态不变。
- 仅扩充 README 系统架构章节，新增任务恢复、模型网关、数据一致性三组 PNG/SVG。已核对图片、相对链接与冻结摘要，未变更工程验收状态。
- 架构补充覆盖共享资产与独立发布、上下文与记忆边界、事实变更及成果复审。新增 profiles、delivery 两组图。静态校验与本地链接、图源检查通过，未执行产品验收。
- README 增补工作流编译、多租户授权、记忆、上下文、反馈评测和工业资产六个设计专题及六组 PNG/SVG。核对全部 20 种节点、12 类资产、15 组图和页内链接。复测 .venv\Scripts\python.exe -X utf8 tools/validate_starter.py --self-test，工程进度与 STEP-025 前置条件未变。
