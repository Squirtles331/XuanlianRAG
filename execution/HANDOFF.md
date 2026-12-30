# Python 开发交接（2026-12-30）

## 单仓三端目录迁移（2026-12-30）

- 基线 `a4b656c`，代码 `341aebe`。现在从 [python/](../python/README.md)、[java/](../java/README.md)、[web/](../web/README.md) 独立启动和测试。根级 `tools/` 保留冻结校验、历史证据和测试基线工具。旧交接命令记录其执行时的目录。Docker 仅有[规划](../docker/README.md)。
- [验证报告](../evidence/20261230-monorepo-341aebe/report.md)与[命令、退出码和摘要](../evidence/20261230-monorepo-341aebe/results.json)记录本次结果。Python 2,248 项和独占库集成 339 项通过，含 WP-011 专项复验 32 项。Java 227 项、Web 286 项、自动合并 40 项通过。浏览器已验证六页和八个业务操作。独立空库实测迁移头为 `0014`，未对原有数据库执行迁移。
- 接续时先在仓库根目录检查 `git status --short --branch`。进入 `python/` 后依次执行 `uv sync --locked --python 3.14`、`uv run --locked python ../tools/validate_starter.py --self-test`、`uv run --locked python ../tools/check_evidence.py` 和 `uv run --locked pytest tests/unit/test_gates.py tests/unit/test_wp011_ci.py -q`。完整分组和隔离要求见 [CI](../.github/workflows/ci.yml) 和本次报告。
- 执行图和正式状态未推进。STEP-048、TC-024-E2E-1、G-S03-E 保持 BLOCKED，STEP-049 仍有前置阻塞。S06 下一步为 STEP-079，当前 Git 已有父子切片实现和 0014 迁移，先按台账核对 WP-040 的实现和验收证据。IN01、IN02、IN03 仍待提供。远程 CI 和在线漏洞查询未执行。

## S06 清洗质量已通过工程验收

- STEP-077、STEP-078 已工程通过。代码 a4be4e7，证据与交接前 HEAD 为 6435e32。见 [WP-039 工程报告](../evidence/20261230-s06-a4be4e7/report.md)、[测试与复测](../evidence/20261230-s06-a4be4e7/results.json)、[清洗协议、资料 API 和实际表结构](../evidence/20261230-s06-a4be4e7/contracts.json)。前置 WP-037 和 WP-038 受共享文档合同、授权及接口变化影响，相关 152 和 171 项全部复验通过，DocumentIR 结构保持一致。
- WP-039 唯一工程用例 4/4。合成资料在 Windows、Python 3.14.5 上完成全量回归，1867 项离线及回环切片、326 项集成，零失败、零跳过。整体行覆盖 94.10%，分支 87.96%。DEF-032 至 DEF-039 已关闭。全项目 368 个验收 Case 中 100 个通过、7 个阻塞、261 个未执行。
- 迁移 0013，规则 m13.1。工作进程重建原主体授权后用 build_cleaner 和 consume 处理 knowledge.parsed。CleanIR.body 隐藏高置信重复页边，blocks 保留所有位置，restore 还原解析修订。GET cleaning 返回分级授权后的报告，字段对照和人工处置另需 APPROVE。已阅或要求更正均保留警告，不构成正式批准。
- TC-039-HUMAN-1、TC-038-HUMAN-2 仍待 IN03 授权、合规样本和人工对照。IN01、IN02 未提供，常驻调度和企业端口仍需接入。未使用真实客户资料、模型服务或生产系统。按用户要求暂缓 Docker，STEP-048、TC-024-E2E-1、G-S03-E 保持阻塞，STEP-049 前置未满足。S06 三个工作包工程通过，G-S06-E 仍未执行。下一可执行项为 STEP-079 父子切片，保留原始位置、清洗修订和表头锚点。
- 临时回环服务已停止。复测时激活 .venv，按报告配置专用回环 PostgreSQL 测试库与 Redis。执行 `python -m alembic upgrade head` 到 0013，再执行 `python -m pytest -o "addopts=-ra --strict-markers" -q tests/contract/test_wp039_normalize.py tests/contract/test_wp039_structure.py tests/contract/test_wp039_transform.py tests/integration/test_wp039_cleaning.py`。完整命令及环境见报告。下文为历史记录，当前状态以 LEDGER 为准。

## S06 多格式文档解析已通过工程验收

- STEP-075、STEP-076 工程通过。实现 fb4c4bd，最终代码 ed6e82e，归档 bfc16d8，交接前 HEAD 为 bfc16d8。见 [WP-038 报告](../evidence/20261230-s06-ed6e82e/report.md)、[测试及缺陷复测](../evidence/20261230-s06-ed6e82e/results.json)、[DocumentIR、OpenAPI 和实库合同](../evidence/20261230-s06-ed6e82e/contracts.json)。
- 唯一工程用例 6/6，包括 B03-E2E 的本机真实 HTTP 验证。离线组 1735 项、集成组 308 项，合计 2043 项，零失败、零跳过。行覆盖 93.72%，分支 87.35%。另做 8 次子进程入口验证。DEF-021 至 DEF-031 已复测关闭。WP-011 依赖门禁、私有注册表、WP-037 目录与鉴权均已回归。全项目 368 个 Case 中 96 个通过、6 个阻塞、266 个未执行。
- M11 扫描分级后由可信工作进程重建原主体授权，使用 build_parser 和 consume 消费 knowledge.ready。质量抽查与批量进度仅提供受权查询。生产身份、扫描端口、常驻调度与真实审批尚待接入。只读原生 PDF 文本，纯扫描件拒绝，文本限 UTF-8，工作簿不执行公式。未使用真实资料、OCR 或付费模型。
- TC-038-HUMAN-2 需 IN03 授权、脱敏与真实资料，保持 BLOCKED。IN01 和 IN02 仍缺。按用户要求跳过 Docker，STEP-048、TC-024-E2E-1 与 G-S03-E 继续阻塞，STEP-049 的工程前置未满足。S06 有两个工作包工程通过，阶段门禁尚未执行。下一项可实施 STEP-077，按 WP-039 建立确定性清洗规则、转换血缘、质量指标及异常人工处理。
- 复测须重新创建独占回环测试库和专用 Redis。本次临时服务已关闭。库名含 test，INDUSTRIAL_ENVIRONMENT 设为 test，INDUSTRIAL_DATABASE_URL 和 INDUSTRIAL_TEST_PG_URL 指向同一测试库，INDUSTRIAL_TEST_REDIS_URL 指向专用实例。激活 .venv 后执行 `python -m alembic upgrade head` 到 0012，再执行 `python -m pytest -o "addopts=-ra --strict-markers" -q tests/integration/test_wp038_parser.py tests/integration/test_wp038_b03.py`。全量命令与门禁见报告。以下为历史交接，当前状态以 LEDGER 为准。

## S06 知识目录及隔离上传已通过工程验收

- STEP-073、STEP-074 已工程通过。实现 1d477cc，最终复测 ce98192，归档 76e4f90。见[WP-037 报告](../evidence/20261229-s06-ce98192/report.md)、[测试及缺陷复测](../evidence/20261229-s06-ce98192/results.json)、[OpenAPI](../evidence/20261229-s06-ce98192/openapi.json)、[实际表结构](../evidence/20261229-s06-ce98192/schema.json)。
- 6 个唯一验收用例通过。数据库 0011。本机 1584 项离线、286 项集成测试通过，零失败、零跳过。新增 147 项。行覆盖 94.08%，分支 86.62%。DEF-014 至 DEF-020 已复测关闭。M05、迁移、鉴权、任务中心、开发切片均在全量复验中。全项目 368 个验收用例中 90 个通过，5 个阻塞，273 个未执行。
- 用户要求暂缓 Docker，本次未启动容器。STEP-048、G-S03-E 和 TC-024-E2E-1 保持 BLOCKED，STEP-049 依赖未满足。S06 仅 WP-037 通过，下一项可独立实施 STEP-075，开发保留出处的 PDF、DOCX、XLSX、CSV、TXT、MD 多格式解析。真实金样本评审仍需 IN03。IN01、IN02 仍缺，未调用线上模型或接触真实资料。
- 资料 API 需可信 agent_access、catalog_factory、M01 显式授权和受控私有目录。上传仅隔离登记，不自动批准扫描或发布。process 执行扫描分级，发布还需核验索引与批准。企业扫描、实际索引、审批、常驻调度及存储保留策略仍需单独装配和验证，本次用虚构端口回执。单文件暂限 8 MiB。
- 复测沿用下方命令，仅在新建独占回环测试库和专用 Redis 运行。测试库名须含 test，INDUSTRIAL_DATABASE_URL 和 INDUSTRIAL_TEST_PG_URL 指向同一库。迁移到 0011 后可加跑 `python -m pytest -o "addopts=-ra --strict-markers" -q tests/integration/test_wp037_catalog.py`。历史阶段的用例数量和数据库版本仅供复盘。

## S03 历史交接


## S03 运行纵向实现完成，容器验收阻塞

- 当前代码 2f1e869，证据提交 81415e2。详见 [WP-024 与 M09 补充证据](../evidence/20261229-s03-2f1e869/report.md)、[逐项记录](../evidence/20261229-s03-2f1e869/results.json)和 [WP-022/023 专项报告](../evidence/20261229-s03-c8ec168/report.md)。本机 1723 项通过、失败和跳过均为 0。行覆盖 93.89%，分支 85.93%。已复验注册、任务、恢复、会话、事件、人工待办。数据库版本 0010。
- [当前台账](LEDGER.json) 显示 STEP-001 至 046 工程通过，STEP-047 已实现，STEP-048 和 G-S03-E 阻塞，S03 工程必需 28/29。368 个验收用例中 84 项 PASS、5 项 BLOCKED、279 项 NOT_RUN。上次交接统计少计了 M09-FUNC、M09-EDGE 和 X-SSE-REVOKE，本次按唯一 Case ID 修正并补充分轨证据。
- 异步提交新增 POST /api/v1/agents/{agent_id}/runs，必须指定精确发布、用途、输入引用与摘要和截止时间。凭据解析、对象存储、动作准入、预算和模型网关通过服务端组合根装配。缺失依赖时拒绝运行。默认入口不使用测试身份、虚构模型或自动批准。生产常驻工作进程、真实身份与计费服务尚未联调。
- 当前最早待补为 STEP-048。Docker Desktop 在本机启动超时，Docker API 返回 500，WSL 报 HCS_E_SERVICE_NOT_AVAILABLE。未改系统配置，Docker Desktop 已恢复原停止状态。先在有可用容器引擎的隔离测试环境执行 docker version 和 docker info，再按 TC-024-E2E-1 验证容器内双智能体、慢请求、取消、幂等和进程重启。已有进程中断和本机 ASGI 证据不能代替该轨。STEP-049 依赖 STEP-048，尚不能开始。
- 按执行图，其他可独立推进的步骤为 STEP-073 知识空间及隔离上传、STEP-097 技能、STEP-099 工具注册。kb_slice 仅为本机开发切片。正式工作流、协同、知识索引、RAG/记忆、工业业务审核、评测、试点和生产不在本次通过范围。
- IN01 未提供阻塞 TC-013-E2E-3，IN02 未提供阻塞 TC-016-MODEL-1、TC-017-MODEL-1、TC-024-MODEL-2。真实客户资料、试点、外发、生产与收费模型均未经批准。远程 CI、在线漏洞库查询未运行。旧 CAS、授权、预算、对账和联合发布专项分支覆盖仍低于建议值。见[缺陷与复测](DEFECTS.md)。
- [S01 与 S02 复验](../evidence/20261229-s02-a4fd64b/report.md)、[智能体注册](../evidence/20261229-s03-36442f3/report.md)、[任务中心](../evidence/20261229-s03-6e3139e/report.md)和[故障恢复](../evidence/20261229-s03-28c00f5/report.md)保留历史命令与结果。

## 复测命令

验证机使用 Windows、Python 3.14.5、PostgreSQL 16.14、Redis 5.0.14.1。以下命令在项目根目录的锁定虚拟环境运行。仅在独占可清空的本地测试库和专用 Redis 执行集成测试，先确认 `INDUSTRIAL_DATABASE_URL` 与 `INDUSTRIAL_TEST_PG_URL` 指向同一隔离测试库，`INDUSTRIAL_TEST_REDIS_URL` 使用专用实例的 0 号库。迁移回退在新建的独立 schema 内验证。完整集成测试仍会清空 Redis、终止自建测试进程并断开测试连接。

```powershell
.\.venv\Scripts\python.exe -X utf8 tools/validate_starter.py --self-test
.\.venv\Scripts\python.exe -X utf8 tools/check_evidence.py
.\.venv\Scripts\python.exe -m alembic upgrade head
.\.venv\Scripts\python.exe -m pytest -o "addopts=-ra --strict-markers" tests/unit tests/security tests/contract tests/integration/kb_slice -q
.\.venv\Scripts\python.exe -m pytest -o "addopts=-ra --strict-markers" tests/integration --ignore=tests/integration/kb_slice -q
```

在 `2f1e869` 复验时，前一组 1462 项、后一组 261 项通过，失败与跳过均为 0。额外执行 python -m pytest -m e2e tests/integration/test_wp024_agent_runs.py 可单独复测本机任务中心六项。覆盖、构建、静态门禁和迁移证据见上述归档。ORM 模块继续使用 Python 3.14 原生注解，冻结规格和执行图不随代码格式化。

## README 文档更新（基于 f2b6a8d）
- 补充系统架构、技术栈、Agent、Skill、RAG 和本地探针示例。仅更新 README 的冻结摘要并固定 LF。未修改规格、执行图和验收结论。
- 使用已有 Python 3.14.5 环境复测。按 README 快速开始运行静态自检和探针测试（4 项通过），本机 /healthz 与 /readyz 均返回 200。无需外发或真实模型。
- 台账下一步仍为 STEP-025，接续前核对工作区已有 S02 改动。外部输入阻塞范围不变。
- README 改用 docs/diagrams/ 下的四张 PNG，保留同名 SVG 源图。后续修改架构图时同步导出 PNG。已检查本地链接、SVG 结构和 PNG 预览，工程状态不变。
- 仅扩充 README 系统架构章节，新增任务恢复、模型网关、数据一致性三组 PNG/SVG。已核对图片、相对链接与冻结摘要，未变更工程验收状态。
- 架构补充覆盖共享资产与独立发布、上下文与记忆边界、事实变更及成果复审。新增 profiles、delivery 两组图。静态校验与本地链接、图源检查通过，未执行产品验收。
- README 增补工作流编译、多租户授权、记忆、上下文、反馈评测和工业资产六个设计专题及六组 PNG/SVG。核对全部 20 种节点、12 类资产、15 组图和页内链接。复测 .venv\Scripts\python.exe -X utf8 tools/validate_starter.py --self-test，工程进度与 STEP-025 前置条件未变。

## Java 管理台角色、登录、文件与短信日志（2026-12-30）

- `7196faa` 增加密码与登录配置、短信日志，补齐角色数据范围与操作授权、双令牌轮换、个人头像和站点图片、配置文件导入、分片续传、文件预览、S3 参数及日志摘要。原有管理登记仍是必需条件，前端页面与接口见[管理台操作说明](../java/kb-system/README.md)。
- [复验记录](../evidence/20261230-java-7196faa/report.md)含工作区和独立检出各 477 项通过、相同 JAR 摘要、浏览器主流程及重启 352 次管理请求和 Java/Python 本机知识库联调 20 次请求。第 4 版快照验证首次成功保存后写入第 5 版。独立检出规格自检通过，保留共享工作区已有 STEP-035 前置失败。
- 在 `java/` 运行 `mvn -B -ntp -C clean verify`，再按[浏览器复验](../java/kb-system/README.md#浏览器复验)验证新实例与重启。涉及权限、文件、配置或依赖变更后复跑这两轮及知识库联调。外部身份与联系方式验证、短信邮件实发、自动回执、对象传输和生产环境未接入。后续接入需取得相应服务与授权。

## Java 租户、通信配置和客户端会话（2026-12-30）

- `cc03c86` 增加租户管理、套餐、短信配置、邮件配置、客户端配置和分析页。身份和应用按当前空间路由，启停与到期即时校验。配置只存引用名，预览不外发。客户端按登记凭据绑定。
- [复验记录](../evidence/20261230-java-cc03c86/report.md)含两轮 423 项测试、浏览器主流程及重启 234 次管理请求、20 次本机知识库请求、旧快照升级和缺失主体文件保护。独立检出静态校验通过。共享工作区另有 STEP-035 前置未通过，未改 Python 台账。
- 从 `java/` 运行 `mvn -B -ntp clean verify` 和 `pwsh -NoProfile -File ./scripts/Start-KbSystem.ps1`，按[双租户说明](../java/kb-system/README.md#试用两个租户)操作。变更权限、会话或存储后复跑主流程和重启测试。恢复实例需同时保留两份主体文件与快照。真实服务商、企业身份、数据库和生产部署均待单独接入与授权。

## Java 应用管理、任务调度与代码生成（2026-12-30）

- `389ee6e` 在本机管理员「开发与调度」增加应用管理、任务管理、任务日志和代码生成。密钥只在签发时显示，应用可读状态和被授权字典。固定频率和 UTC Cron 驱动三种内置巡检。导入离线表结构可保存字段映射、预览和下载 Java、SQL、Vue 及 TypeScript。
- [复验记录](../evidence/20261230-java-389ee6e/report.md)含两轮独立的 391 项 Maven 测试、浏览器主流程 82 次请求及重启 40 次请求。两次下载内容一致，真实 ZIP 经过编译和虚构设备样例复验。失败及整改见 DEF-JAVA-009 至 012。未改 Python 执行图及台账。
- 从 `java/` 运行 `mvn -B -ntp clean verify` 和 `pwsh -NoProfile -File ./scripts/Start-KbSystem.ps1`，按[操作说明](../java/kb-system/README.md#开发与调度)试用。更改权限、快照、调度或模板后应重跑双用户流程、重启及生成物测试。下一步可在独立开发宿主验证行级权限和业务校验。企业身份、外部网关、分布式调度及生产部署均未接入。

## Java 管理台基础功能补齐（2026-12-30）

- `f69d1b3` 延续下文第一批系统管理功能。新增工作台、个人中心、定向和定时公告、消息中心、私有文件及回收站、存储配置、登录安全、在线会话与系统日志。补充用户及部门导入导出、批量角色分配、字典颜色、站点图标和主题。新接口先 `POST /api/v1/system/login`，后续同时携带 Bearer 和 `X-System-Session`。已有管理快照首次成功写入时升级。
- [复验记录](../evidence/20261230-java-57d172e/report.md)含 345 项 Maven 测试、双用户浏览器 54 次请求、重启 21 次请求和原知识库接口 20 次联调。`57d172e` 复用本机登记检查进程，保留逐请求身份与文件权限复核。首次构建及退出 503 记录在 DEF-JAVA-008。仓库内其他工作包及 Python 台账独立维护。
- 从 `java/` 运行 `mvn -B -ntp clean verify`，使用 `pwsh -NoProfile -File ./scripts/Start-KbSystem.ps1` 试用。修改管理接口、权限、持久化或页面后按[操作说明](../java/kb-system/README.md)在独立实例执行两轮浏览器检查，再单独运行 `pwsh -NoProfile -File ./scripts/Test-KbLocal.ps1`。下一项可独立验证 Windows 持续负载下的并发容量。企业身份、外发和生产存储仍待独立授权与验证。

## Java 操作日志、分页与系统管理（2026-12-30）

- 本机 Java 分支独立于 Python 工作包。分页 `2a561a6`、离线看板 `d4e384d`、Windows 日志编码 `bde7f02` 及双用户脚本 `813aa43` 的[复验记录](../evidence/20261230-java-bde7f02/report.md)包含 251 项串行测试与 20 次本机业务请求。
- 系统管理 `7b251cc` 增加用户、角色、菜单、部门、字典及站点参数，见[功能对照和接口](../java/kb-system/README.md)。[管理台复验](../evidence/20261230-java-7b251cc/report.md)记录独立构建 284 项全通过，工作区定向重建 55 项全通过，两个 JAR 摘要一致。默认不开启，独立验证采用本机虚构主体，未调整八项知识库接口或 Python 台账。
- 从 `java/` 运行 `mvn -B -ntp clean verify`，随后运行 `pwsh -NoProfile -File ./scripts/Start-KbSystem.ps1`。使用终端提示的私有凭据在 `/system/` 验证，退出后可单独执行 `pwsh -NoProfile -File ./scripts/Test-KbLocal.ps1`。避免 IDE 与 Maven 同时写 target。重改权限、存储或接口后需复跑 SystemServiceTest、LocalSystemStoreTest、SystemHttpTest、KbExposedSurfaceTest 与浏览器双用户流程。
- 可继续补本机站内公告和个人中心。企业身份仍缺 IN01，不将本机管理角色映射为正式权限。未触发外发、收费、远程 CI 或生产部署。

## 知识库 Java 与 Web 工程重构（独立于 Python 阶段）

- 原始基线 `97d412a`。已拆分三个 Maven 模块及 Vue 工程目录，保留六页界面、八项 API 和原启动地址。源码树、失败与复测见[工程报告](../evidence/kb-continew-97d412a.md)。
- 在 Windows 上从 `services/java` 执行 `mvn -B -ntp clean verify`。在 `web` 使用 Node 22.23.4 执行 `npm ci`、`npm run lint`、`npm test`、`npm run build`。Java 27 项、Web 270 项通过。后续若调整布局或授权链路，重新运行浏览器对比和本机三端联调。
- 本次未推进 Python 执行图。接续前以实时 LEDGER 和并行工作区为准。企业身份与真实外部输入仍按原规则核验，远程 CI 和正式验收未执行。
