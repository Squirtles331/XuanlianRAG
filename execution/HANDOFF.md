# 开发交接台账（S01 完成，S02 待开始）
- Git HEAD: f93a7c6（S01 实现+证据+台账绑定）；历史：eecbc6c/6088c96/675bf48/b8c5723（S00）
- 阶段状态：**S00+S01 全部 24 步 ENGINEERING_PASS；G-S00-E、G-S01-E 门禁均 PASS**
- Case 状态：28 项 PASS（S00 13 + S01 15）；其余 340 项 NOT_RUN；集成轨 15 项全部真实执行
- 缺陷状态：DEF-001/003/004 已关闭；DEF-002 非阻塞登记（冻结项待授权）
- 关键决策：D-001~D-006（校验器整改/文件处置/Python3.14.5 基线/冻结哈希保护/本地真实服务替代容器/psycopg LGPL）
- 工程底座事实：
  - pyproject.toml + uv.lock 权威锁（95 包，--locked 可复现）
  - src/industrial_ai 分层：bootstrap/contracts/domain/infrastructure/interfaces
  - 11 张权威表 ORM + Alembic 0001/0002（真实 PG 演练可逆）
  - UoW + RunStateCAS（状态机决策表对齐）、Outbox/Inbox/lease-fence/Redis 传输
  - 三道质量门禁 + expand_docstrings 维护工具 + CI（quality/integration 双作业）
  - 结构化日志脱敏 + OTel 指标基元 + compose 编排
- 本机真实测试环境：PostgreSQL 16.4（localhost:54329，独立二进制安装）+ Redis 5.0.14（localhost:6399）；无 Docker（compose 文件供容器环境复现）
- 复测命令（全部退出码 0）：
  - `uv run pytest tests/unit -q`（38 passed）
  - `uv run pytest tests/integration -q -m integration`（12 passed）
  - `uv run ruff check src tests tools` / `uv run mypy`
  - `python tools/check_comments.py` / `check_architecture.py` / `check_secrets.py`
  - `python tools/validate_starter.py --self-test`
- 下一可执行 STEP：STEP-025（S02/WP-013 治理模块实施：身份/权限/审计基座），E=G-S01-E 已 PASS
- 外部阻塞 IN：IN01~IN13 全部 NOT_PROVIDED（阻塞映射见 evidence/step-009-test-baseline.md），不阻塞 S02 安全工程轨
- S02 注意事项：
  - 身份契约（IN01）缺失：M01 身份基座按 05 冻结语义实现"身份再校验/凭据引用"，真实 Java issuer 联调 BLOCKED
  - 模型网关（M03）真实 provider 需 IN02：实现网关协议/预算/限流/降级工程轨，真实调用 BLOCKED
  - ORM 模块禁用 future annotations；psycopg 用 conninfo_to_dict
  - 冻结文件已由 ruff extend-exclude + .gitattributes 保护，格式化工具勿触碰

## README 文档更新（基于 f2b6a8d）
- 补充系统架构、技术栈、Agent、Skill、RAG 和本地探针示例。仅更新 README 的冻结摘要并固定 LF。未修改规格、执行图和验收结论。
- 使用已有 Python 3.14.5 环境复测。按 README 快速开始运行静态自检和探针测试（4 项通过），本机 /healthz 与 /readyz 均返回 200。无需外发或真实模型。
- 台账下一步仍为 STEP-025，接续前核对工作区已有 S02 改动。外部输入阻塞范围不变。
- README 改用 docs/diagrams/ 下的四张 PNG，保留同名 SVG 源图。后续修改架构图时同步导出 PNG。已检查本地链接、SVG 结构和 PNG 预览，工程状态不变。
- 仅扩充 README 系统架构章节，新增任务恢复、模型网关、数据一致性三组 PNG/SVG。已核对图片、相对链接与冻结摘要，未变更工程验收状态。
- 架构补充覆盖共享资产与独立发布、上下文与记忆边界、事实变更及成果复审。新增 profiles、delivery 两组图。静态校验与本地链接、图源检查通过，未执行产品验收。
- README 增补工作流编译、多租户授权、记忆、上下文、反馈评测和工业资产六个设计专题及六组 PNG/SVG。核对全部 20 种节点、12 类资产、15 组图和页内链接。复测 .venv\Scripts\python.exe -X utf8 tools/validate_starter.py --self-test，工程进度与 STEP-025 前置条件未变。

## 知识库 Java 与 Web 工程重构（独立于 Python 阶段）

- 原始基线 `97d412a`。已拆分三个 Maven 模块及 Vue 工程目录，保留六页界面、八项 API 和原启动地址。源码树、失败与复测见[工程报告](../evidence/kb-continew-97d412a.md)。
- 在 Windows 上从 `services/java` 执行 `mvn -B -ntp clean verify`。在 `web` 使用 Node 22.23.4 执行 `npm ci`、`npm run lint`、`npm test`、`npm run build`。Java 27 项、Web 270 项通过。后续若调整布局或授权链路，重新运行浏览器对比和本机三端联调。
- 本次未推进 Python 执行图。接续前以实时 LEDGER 和并行工作区为准。企业身份与真实外部输入仍按原规则核验，远程 CI 和正式验收未执行。
