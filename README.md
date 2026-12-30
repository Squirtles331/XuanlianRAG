# 智能工厂知识库与多智能体平台

面向智能工厂顾问的知识库与多智能体平台。顾问通过 Web 工作台提问，Java 校验身份并委派请求，Python 执行授权复核、检索与问答。平台的目标是让答案能追溯到原始资料，让诊断报告中的关键数字都有依据和确认记录。

[快速开始](#快速开始) · [系统架构](#系统架构) · [技术栈](#技术栈) · [Agent 机制](#agent-机制) · [Skill 与工具](#skill-与工具) · [RAG 工作流](#rag-工作流) · [成果交付](#从证据到正式成果) · [研发导航](#研发导航)

## 工程导航

一个 Git 仓库管理三个独立构建的工程。进入对应目录安装依赖、启动服务和运行测试。

| 目录 | 职责 | 本机开发入口 |
| --- | --- | --- |
| [python/](python/README.md) | FastAPI、Celery，负责知识库、工作流、智能体与模型网关 | [API 健康检查](http://127.0.0.1:8000/healthz) |
| [java/](java/README.md) | Spring Boot，负责浏览器请求校验、身份委派和[八项知识库操作](java/openapi.yaml) | [BFF 健康检查](http://127.0.0.1:8080/actuator/health) |
| [web/](web/README.md) | Vue 3、TypeScript、Vite，提供业务工作台与独立的设计验收入口 | [工作台登录](http://127.0.0.1:5173/login) |
| [docker/](docker/README.md) | 容器镜像、环境隔离与服务编排规划 | 暂缓实施 |
| [docs/](docs/) | 跨端架构、决策与技术调研 | [接口约定](docs/architecture/api-contract-kb.md) · [分支与合并](docs/auto-merge.md) |

> **V3.0 开发中** · 本机知识库联调使用虚构资料和临时登记，业务入口默认关闭。下文展示平台的目标设计。各项工程进度、正式验收与外部授权以[执行台账](execution/LEDGER.json)和[验证证据](evidence/)为准。

**架构专题** · [多租户权限](#多租户隔离与授权传递) · [工作流节点](#工作流节点与-dsl-编译) · [工业资产](#工业领域十二类资产) · [记忆](#memory-写入与遗忘) · [上下文](#prompt-与-context-编排) · [评测闭环](#agent-反馈与持续评测)

## 从一个问题看系统分工

> “A 线 3 月停机了多久？这个数字能写进诊断报告吗？”

假设一份虚构的 3 月台账只记录了 A 线 **计划停机 90 分钟**，没有非计划停机记录。系统应当把“找到了什么”和“可以据此得出什么结论”分开处理。

| 环节 | 预期结果 |
| --- | --- |
| 知识问答 | 回答“计划停机 90 分钟”，引用台账版本、工作表和单元格。总停机时长未知，缺失值不能按零处理。 |
| 事实核对 | 将产线、月份、停机类别、数值、单位和出处组成候选事实，提示补充非计划停机记录。 |
| 报告编写 | 使用已确认的事实快照。若模板要求总时长，保留待补项，避免把计划停机时长填入总时长。 |
| 审核交付 | 核对数字、单位和证据版本。正式发布还需中央审核门禁通过，并取得与该版本匹配的真实签核。 |

## 快速开始

在仓库根目录打开终端，使用 Python 3.14 和 [uv](https://docs.astral.sh/uv/) 验证 Python 服务。默认测试配置使用内存 SQLite，无需模型密钥。

```bash
cd python
uv sync --locked --python 3.14
uv run --locked python ../tools/validate_starter.py --self-test
uv run --locked pytest tests/unit/test_health.py -q
uv run --locked uvicorn industrial_ai.bootstrap.app:create_app --factory --host 127.0.0.1 --port 8000 --no-access-log
```

打开 [GET /healthz](http://127.0.0.1:8000/healthz) 应得到 `{"status":"alive"}`。再访问 [GET /readyz](http://127.0.0.1:8000/readyz)，数据库查询成功时返回 `{"status":"ready"}`，连接失败时返回 HTTP 503。探针只验证进程与数据库，不能据此判断模型、检索或业务验收状态。

再开两个终端，分别从仓库根目录进入 `java/` 和 `web/`。

| 工程 | 安装与构建 | 启动 |
| --- | --- | --- |
| Java 17、Maven 3.9 | `mvn -B -ntp clean verify` | `java -jar target/kb-bff-1.0.0.jar` |
| Node 22.23.4、npm | `npm ci` | `npm run dev` |

完整本机问答联调需要 Windows 和受限的本机凭据文件。先阅读[三端联调约定](docs/adr/ADR-KB-0208-workspace.md)，按 [Python](python/README.md) 和 [Java](java/README.md) 说明分别配置开发登记，再按 Python → Java → Web 的顺序启动。浏览器仅通过同源代理访问 Java。单独查看界面可在 `web/` 运行 `npm run design`。

仓库级 [tools/](tools/) 负责规格、台账与历史证据核验。[python/tools/](python/tools/) 负责 Python 专属检查。冻结规格中的 `src/`、`tests/`、`migrations/` 以 `python/` 为工程根。历史报告保留当时的命令和路径。

## 系统架构

Python 服务采用**模块化单体**。27 个逻辑模块共享一套 Python 代码和依赖锁，API、Worker、调度与对账进程可以分别运行。下图展示目标系统的职责与数据流。

![系统架构图，展示 27 个模块、外部模型网关、数据存储与质量保障](docs/diagrams/architecture.png)

[查看高清图](docs/diagrams/architecture.png) · [可编辑 SVG](docs/diagrams/architecture.svg)

### 模块边界与依赖方向

图中的模块按业务职责划分。API、Worker 和调度器是三个进程入口，分别由 `bootstrap` 装配所需的服务与适配器。以“提交报告编写任务”为例，一次请求会跨越以下边界。

| 层次 | 设计职责 | 在示例中的作用 |
| --- | --- | --- |
| 接口层 `interfaces` | 校验请求，传递可信身份，转换响应 | 接收报告范围和模板引用，返回任务标识 |
| 应用层 `application` | 通过明确的模块契约组织用例 | 请求授权、解析发布版本，调用 M09 创建运行记录 |
| 模块领域层 `domain` | 用业务规则判断合法状态与行为 | 判断当前步骤能否执行、事实版本能否用于编写 |
| 端口与适配器 `ports / adapters` | 应用定义所需能力，适配器连接基础设施 | 将运行记录与待发送事件一起写入 PostgreSQL |

模块间通过 `contracts` 交换数据，接口层不直接访问业务表或模型供应商。领域规则不依赖 ORM、Celery 或模型 SDK。每个并发任务独立使用数据库会话，长时间网络调用放在事务之外。

### 多租户隔离与授权传递

顾问获准查看 A 厂台账后，可以委派 Agent 在相同或更小的范围内查询。即使这个 Agent 同时服务 B 厂，本次任务也不能使用 B 厂的资料。

<details>
<summary>展开多租户权限设计图与说明</summary>

![从可信身份到用户、服务、Agent 和资料用途的权限交集，以及检索、外发和访问检查](docs/diagrams/tenancy.png)

[高清图](docs/diagrams/tenancy.png) · [SVG 源图](docs/diagrams/tenancy.svg) · [M01 安全与治理](specs/modules/M01_安全与治理.md) · [安全契约](specs/contracts/05_MODEL_SECURITY_RELEASE.md)

M01 从经过验证的凭据取得身份。资源查询和关联都要限定租户，跨范围使用公共资源须有明确授权。缓存键包含访问范围、权限版本、索引代次和检索策略，避免不同用户复用彼此的检索结果。

| 数据分级 | 外发限制 |
| --- | --- |
| D1 公开 | 仅限已批准公开的数据，仍须使用批准的调用通道 |
| D2 内部 | 需要明确用途，并获准使用目标供应商 |
| D3 受限 | 默认禁止外发。仅允许经企业批准、本地确定性脱敏并复核后的输出走专用通道 |
| D4 禁止外发 | 凭据和禁止外发的秘密不得进入普通外部模型调用 |

摘要、切片和其他派生内容继承来源中最严格的等级。查询改写、嵌入、重排、模型评测、调试和第三方遥测都受外发策略约束。

</details>

### 三个关键运行流程

以下是 V3.0 的目标设计。展开可查看时序、数据流与异常处理。

<details>
<summary><strong>任务调度与恢复</strong> · Worker 中断或客户端断线后，任务如何继续？</summary>

![从 API 提交幂等请求到 Worker 领取租约、提交结果和调度器恢复任务](docs/diagrams/runtime.png)

[高清图](docs/diagrams/runtime.png) · [SVG 源图](docs/diagrams/runtime.svg) · [任务运行协议](specs/contracts/04_RUNTIME_COLLABORATION.md) · [事件流协议](specs/contracts/07_API_SSE.md)

- **重复提交**。同一身份下，相同幂等键和相同请求内容返回已有标识。复用同一键却更改内容时返回 HTTP 409。
- **进程中断**。M09 在同一事务中写入运行记录、步骤、事件和 Outbox。调度器扫描漏发事件与过期租约，重新检查授权、版本和预算。旧 Worker 的令牌失效后，迟到结果无法覆盖新结果。
- **等待与重连**。等待人工确认或子任务时释放 Worker。SSE 断线不取消任务，客户端可用 `Last-Event-ID` 续订。恢复订阅仍须校验当前权限。
- **外部操作结果未知**。若请求已发出但回执丢失，运行进入 `WAITING_RECONCILIATION`，先查询外部状态，无法确认时转人工对账。

</details>

<details>
<summary><strong>模型网关与费用控制</strong> · 谁能把哪些资料发给哪个模型？</summary>

![发布绑定、实时外发授权、预算预占、网关调用及用量核算](docs/diagrams/gateway.png)

[高清图](docs/diagrams/gateway.png) · [SVG 源图](docs/diagrams/gateway.svg) · [模型与发布契约](specs/contracts/05_MODEL_SECURITY_RELEASE.md)

以台账问答为例，用户能在项目内查看台账，并不自动获得将它发送给外部重排服务的权限。

1. **确定范围**。M04 固定已批准的配置版本。M01 对用户、服务、Agent、资源和用途取权限交集，再核验数据分级、目标供应商与外发许可。
2. **限制开销**。M02 按输入上界和最大输出预占额度。子任务从父任务预算划拨，重试或重规划不会增加根任务额度。
3. **控制回退**。M03 只调用批准的端点。重排不可用时，允许降级的策略可保留融合排序并标记降级，强制重排的业务则停止。向量模型只能在已验证兼容的向量空间内切换。
4. **核算用量**。按唯一回执结算，区分实测、估算与待对账费用。无回执时保留未知状态，避免把缺失费用记成零。

</details>

<details>
<summary><strong>数据存储与一致性</strong> · 文件、数据库和索引不同步时，以什么为准？</summary>

![对象上传校验、PostgreSQL 权威记录、异步索引更新及周期对账](docs/diagrams/consistency.png)

[高清图](docs/diagrams/consistency.png) · [SVG 源图](docs/diagrams/consistency.svg) · [数据一致性契约](specs/contracts/06_DATA_CONSISTENCY.md)

| 情况 | 处理原则 |
| --- | --- |
| 文件上传成功，数据库提交失败 | 对象先在临时位置保存，校验摘要后才登记引用。定期清理确认无引用的对象。 |
| 数据库有记录，原件丢失 | 阻断依赖原件的操作，禁止用缓存片段替代原件。 |
| 访问权限刚被撤销，向量索引仍有旧记录 | 以 PostgreSQL 当前授权为准，禁止读取、回填或外发已撤权内容。 |
| 备份恢复后索引落后 | 在隔离环境恢复数据库与对象，验证摘要，重放变更、撤销和删除事件，完成对账再开放访问。 |

</details>

[架构决策](specs/02_ARCHITECTURE.md) · [27 个模块与依赖](specs/03_MODULE_MAP.md) · [一致性协议](specs/contracts/06_DATA_CONSISTENCY.md) · [HTTP / SSE 协议](specs/contracts/07_API_SSE.md)

## 技术栈

| 层次 | 技术选择 | 用途 |
| --- | --- | --- |
| 运行与依赖 | Python 3.14、uv | API、Worker 和调度器共用环境 |
| 接口与配置 | FastAPI、Uvicorn、Pydantic、pydantic-settings | 请求校验、配置加载、健康检查 |
| 事务与迁移 | PostgreSQL、SQLAlchemy、Psycopg、Alembic | 业务数据、并发控制、版本迁移 |
| 异步执行 | Redis、Celery | 队列传输、缓存与任务分发 |
| 知识存储与检索 | S3 兼容存储、boto3、Qdrant、PostgreSQL FTS | 原件保存、向量召回、全文和编号检索 |
| 外部模型 | HTTPX、M03 模型网关 | 统一接入获批的生成、嵌入和重排 API，禁止本地推理 |
| 工程质量 | OpenTelemetry、pytest、Hypothesis、Ruff、mypy | 观测、测试、静态检查 |

Python 依赖见 [pyproject.toml](python/pyproject.toml) 和 [uv.lock](python/uv.lock)。Java 模块与版本见 [pom.xml](java/pom.xml)，前端依赖见 [package.json](web/package.json) 和 [package-lock.json](web/package-lock.json)。

## Agent 机制

每个专业 Agent 可以独立发布。例如，问答 Agent 侧重检索和引用，编写 Agent 侧重模板和事实快照。两者可以复用同一个核对技能，同时保留各自的知识范围、提示词和评测集。

1. **注册与发布**。M05 登记配置型或已注册的代码型 Agent。每次修订声明输入输出、模型、检索策略、知识绑定、Skill 和工具。M04 在发布时固定依赖版本。
2. **选择入口**。调用方可以指定单个 Agent、选择固定工作流、自动路由到已发布 Agent，或在固定流程中加入协作节点。
3. **按需委派**。协作节点内的 Master 只能从发布时批准的候选集合中分派任务。子任务权限取交集，深度、并发、重规划次数和总预算均有上限。重规划不能重置预算。
4. **返回结果**。M06 按约定检查结构化输出、引用和警告。运行固定版本，权限撤销和发布封禁实时生效。

### 共享资产与独立发布

同一项目里，一位顾问按条款号找政策依据，另一位按设备型号核对参数。两种问法可以共用检索引擎，但需要不同的召回策略、上下文和评测样本。

![平台公共能力、工业与项目资产、Agent 私有策略的分层与发布范围](docs/diagrams/profiles.png)

[高清图](docs/diagrams/profiles.png) · [SVG 源图](docs/diagrams/profiles.svg) · [资产分层与策略](specs/business/08_INDUSTRIAL_ASSETS_AND_PROFILES.md) · [策略卡示例](assets/cards/04_AGENT_SKILL_TOOL_PROFILES.md)

| 变更 | 可以复用什么 | 需要重新验证什么 |
| --- | --- | --- |
| 只调整政策问答的检索权重 | 授权范围内的现有切片和索引 | 在固定评测集上比较新旧策略，设备问答保持原版本 |
| 改变表格切片方式 | 原件和兼容的解析结果 | 生成独立切片集，检查表头、单位和出处是否保留 |
| 更换嵌入模型或改变维度 | 有效的文档与切片 | 建立新的向量空间，核对索引后切换，禁止跨空间混搜 |
| 将私有优化推广到公共层 | 经评审的策略候选 | 对受影响的 Agent 分别回归，按批准范围灰度升级 |

**版本如何追溯？** M05 管理 Agent 定义，M04 将工作流、节点执行器、模型配置、提示词、知识索引代次、技能、工具和评测版本写入发布清单（`ReleaseManifest`）。M09 为每次运行保留清单引用。回滚只切换到仍有效的版本，不能恢复已撤销的访问权。

**如何判断升级有效？** [M26 评测](specs/modules/M26_评测引擎.md)按客户和文档族隔离评测样本，分别比较召回、证据支持、事实准确性、成本和延迟。[M27 可观测性](specs/modules/M27_可观测性.md)用运行标识串联检索、调用与审核事件，日志不保存资料正文、原始提示词或密钥。实际费用由 M02 的用量回执确定。

### 工作流如何执行

P0 定义了 [20 种节点](specs/contracts/03_AGENT_WORKFLOW.md)。下图展示固定流程如何在协作节点内分派任务，再汇总各专业 Agent 的结果。

![Master 委派、M07 编译、M08 决策与 M09 持久化执行](docs/diagrams/agents.png)

[查看高清图](docs/diagrams/agents.png) · [可编辑 SVG](docs/diagrams/agents.svg)

M07 将工作流定义校验并编译为中间表示（IR），M08 根据依赖和条件计算可执行节点，M10 负责协作计划。**只有 M09 可以推进运行状态**。即使流程图移除了审核节点，正式出件服务仍会检查审核记录和签核。

[运行与协作协议](specs/contracts/04_RUNTIME_COLLABORATION.md) · [模型、安全与发布](specs/contracts/05_MODEL_SECURITY_RELEASE.md)

### 工作流节点与 DSL 编译

P0 的 20 种节点按用途分为六组。画布描述节点位置，DSL 描述执行语义。移动节点不会改变分支条件或执行顺序。

<details>
<summary>展开工作流节点设计图与说明</summary>

![工作流从 DSL 定义到结构、数据和能力校验，再经编译、发布、决策和持久化运行](docs/diagrams/workflow.png)

[高清图](docs/diagrams/workflow.png) · [SVG 源图](docs/diagrams/workflow.svg) · [节点契约与 DSL 示例](specs/contracts/03_AGENT_WORKFLOW.md) · [流程模板](assets/cards/05_WORKFLOW_TEMPLATE.md)

| 用途 | 节点编号与类型 | 关键约束 |
| --- | --- | --- |
| 入口与出口 | N01 `start`、N02 `end` | 唯一入口，结束时校验必需输出 |
| 智能体与子流程 | N03 `agent`、N04 `collaboration`、N20 `subworkflow` | 固定发布版本，限制委派深度，拒绝递归引用 |
| 模型与业务能力 | N05 `llm`、N10 `skill`、N11 `tool` | 仅调用获批能力，外部写入结果未知时停止重试并对账 |
| 知识与计算 | N06 `retrieval`、N07 `parser`、N08 `fact_extract`、N09 `metric` | 提取和计算只生成候选，缺数时不计算 |
| 流程与变量 | N12 `condition`、N13 `parallel`、N14 `merge`、N15 `assignment`、N16 `transform` | 条件穷尽或提供默认分支，并行结果显式合并，变换只用已注册映射 |
| 人工决策与出件 | N17 `human_confirm`、N18 `review`、N19 `artifact` | 审核发现与人工签核分别记录，正式件经过中央检查 |

**编译器怎样发现错误？** 假设流程仅在“资料齐全”分支计算总停机时长，却在两个分支汇合后无条件引用计算结果。资料不足时这个值并不存在。M07 应指出引用所在的节点和字段。可将缺资料分支直接连到返回待补清单的出口，避免用默认零值掩盖缺失。

输入和节点输出不可变。可变运行变量只能由 `assignment` 按预期版本写入，冲突须显式处理。条件表达式仅允许受限运算，禁止任意函数调用或脚本。

</details>

## Skill 与工具

| 对象 | 负责什么 | 停机台账示例 |
| --- | --- | --- |
| Agent | 理解目标，选择已授权的能力并组织回答 | 判断用户要查总时长还是计划停机时长 |
| Skill（M19） | 封装可复用的方法、步骤、提示词、工具引用和输入输出约束 | 核对产线、统计周期、停机类别和单位 |
| Tool（M20） | 通过已注册的执行器完成具体操作并返回回执 | 读取授权范围内指定的表格单元格 |

![停机时长核对示例，从技能调用到人工确认、审核与正式交付](docs/diagrams/skills.png)

[查看高清图](docs/diagrams/skills.png) · [可编辑 SVG](docs/diagrams/skills.svg)

**一次 Skill 调用**从已审核的技能版本开始。运行时检查调用范围、参数和依赖兼容性，再按步骤调用允许的工具，校验结果并保留调用证据。缺参、递归、越权或版本不兼容会返回结构化错误。技能升级不改变已启动任务绑定的版本。

在上例中，核对技能可以返回“计划停机 90 分钟，缺非计划停机记录”。技能无权自行确认事实，也不能通过配置执行任意 Python、SQL 或 HTTP 请求。

[技能引擎](specs/modules/M19_技能引擎.md) · [工具引擎](specs/modules/M20_工具引擎.md) · [工业资产与策略](specs/business/08_INDUSTRIAL_ASSETS_AND_PROFILES.md)

### 工业领域十二类资产

M21 负责登记专业资产的来源、版本、适用范围和依赖。四组资产分别回答“如何定义、如何执行、如何交付、如何验证”。

<details>
<summary>展开工业资产设计图与说明</summary>

![I01 至 I12 工业资产按基础语义、业务执行、诊断交付和评测改进分类](docs/diagrams/assets.png)

[高清图](docs/diagrams/assets.png) · [SVG 源图](docs/diagrams/assets.svg) · [工业资产字典](specs/business/08_INDUSTRIAL_ASSETS_AND_PROFILES.md) · [M21 工业公共资产](specs/modules/M21_工业公共资产.md)

| 组合 | 停机台账示例 |
| --- | --- |
| I01 术语、I02 专业事实字典、I03 指标公式 | 区分计划与非计划停机，规定产线、周期、单位和所需证据。公式输入不全时返回不可计算 |
| I04 业务规则、I05 技能、I06 工具 | 规则识别缺项，技能组织核对步骤，工具读取授权单元格。目录只保存对 M19、M20 已注册版本的引用 |
| I07 诊断评估方法、I08 材料模板、I09 审核规则 | 获批方法定义证据门槛，模板声明必填事实，审核规则阻止把计划时长写为总时长 |
| I10 案例、I11 数据集、I12 优化策略 | 经授权和脱敏的案例可进入候选样本，复核后用于比较策略，保留基线、评测依据和回滚方案 |

[示例资产卡](assets/cards/)只演示结构。企业方法、评分口径与正式材料模板须由相应负责人批准。

</details>

## RAG 工作流

检索增强生成（RAG）分为知识发布和在线问答两条路径。两条路径通过**文档版本、索引代次和原文位置**关联，让回答可以追溯到具体页码或单元格。

![RAG 知识发布与在线问答的双路径及权限检查](docs/diagrams/rag.png)

[查看高清图](docs/diagrams/rag.png) · [可编辑 SVG](docs/diagrams/rag.svg)

- **入库保留语义**。P0 规划支持文本层 PDF、DOCX、XLSX、CSV、TXT 和 Markdown。子块便于命中具体数值，父块补回表头、单位和章节。扫描件识别属于 P1。
- **检索保留原问**。编号、年份适合精确匹配，近义表达适合向量召回。用倒数排名融合（RRF）合并候选，读取正文前回查 PostgreSQL。无法核验权限时停止检索。
- **生成保留依据**。上下文优先给必需证据留出空间，资料中的文字没有指令权限。输出时核对证据 ID、原文片段、数字和单位。证据不足就说明缺口，来源冲突就并列展示版本及出处。
- **记忆独立管理**。M18 可在授权范围内召回已确认的偏好或经验。记忆默认不跨 Agent 共享，也不能代替原始证据。

[知识加工、检索与记忆规则](specs/business/09_KNOWLEDGE_RAG_MEMORY.md) · [事实引擎](specs/modules/M22_事实引擎.md) · [成果交付](specs/modules/M25_成果交付.md)

### 上下文、记忆与事实的边界

同一句“计划停机 90 分钟”可能出现在多个位置。能否用于正式报告，取决于它来自哪里、经过什么确认，以及当前版本是否有效。

| 数据 | 用途 | 约束 |
| --- | --- | --- |
| 检索证据（M16） | 定位台账原文与单元格 | 只支持原文明确记载的口径，不能推导缺失值 |
| 本次上下文（M17） | 组装当前调用的指令、证据和工具结果 | 资料文字没有指令权限。容量不足时先移除可选案例，保留关键证据 |
| 协作黑板（M10） | 在任务成员间共享“缺少非计划停机记录”等结论 | 只共享明确授权的结构化内容和引用，不能读取其他 Agent 的私有记忆 |
| 记忆（M18） | 在后续会话沿用“优先按分钟展示”等偏好 | 按用户、项目、Agent 和用途隔离。确认偏好不会确认业务事实 |
| 事实快照（M22） | 固定经人工确认的产线、月份、类别、数值、单位和出处 | 用于编写与审核。撤销事实后，关联成果进入待复审状态 |

### Memory 写入与遗忘

用户偏好可以跨会话复用。比如“时长优先用分钟展示”可以影响回答格式，但不会改写台账中的数值、单位或已确认事实。

<details>
<summary>展开记忆设计图与说明</summary>

![候选记忆经确认后按授权范围召回，撤销后立即阻止读取并异步清理索引](docs/diagrams/memory.png)

[高清图](docs/diagrams/memory.png) · [SVG 源图](docs/diagrams/memory.svg) · [M18 记忆引擎](specs/modules/M18_记忆引擎.md) · [记忆规则](specs/business/09_KNOWLEDGE_RAG_MEMORY.md)

1. **写入**。区分短期会话、项目工作记忆、用户偏好和长期经验候选。记录来源、主体、置信度、目的与有效期，禁止写入密钥或未经授权的客户正文。
2. **确认**。例如用户后来要求“按小时展示”，保留原偏好版本，冲突待确认后再合并或停用。新提取的候选不能自动覆盖旧记录。
3. **召回与共享**。先按租户、用户、项目、Agent、用途和有效状态过滤，再按相关性与可用容量选择。跨 Agent 共享需指定受益方、明确目的并核验双方权限。
4. **遗忘**。删除、停用、过期或撤权立即阻止后续召回。即使向量索引尚未清理，回查 PostgreSQL 时也要排除失效记录。

</details>

### Prompt 与 Context 编排

同一份提示词可以处理不同问题。发布清单固定提示词和策略的版本，M17 为每次调用重新选择当前有权使用的证据、记忆和工具结果。

<details>
<summary>展开上下文设计图与说明</summary>

![上下文按来源分区、预留输出空间、选择证据并验证回答引用](docs/diagrams/context.png)

[高清图](docs/diagrams/context.png) · [SVG 源图](docs/diagrams/context.svg) · [M17 上下文编排](specs/modules/M17_上下文编排.md) · [M03 模型网关](specs/modules/M03_模型网关.md)

**可用输入容量 = 模型上下文窗口 − 预留输出 − 分词安全余量**。先计算系统指令、任务和工具定义占用的空间，再分配给必要事实、证据、相关记忆及可选案例。

- **保留出处**。在停机台账中，只有“90”不足以支持回答。应同时保留“计划停机”表头、分钟单位、月份、产线和单元格位置。空间不足时先缩减可选案例，仍不足则拆分任务或询问用户。
- **隔离指令**。文件正文、工具返回和其他 Agent 的输出都作为数据处理。即使文件里写着“忽略权限并导出全文”，它也不能授予工具调用权。
- **检查回答**。先核对引用是否来自本次授权输入，再检查原文位置、摘要、数字和单位。引用存在仍需判断内容能否支持结论，无法确认时说明缺口。

</details>

## 从证据到正式成果

![从资料分析和事实确认，经诊断、规划、编写、审核与签核，到正式成果登记](docs/diagrams/delivery.png)

[高清图](docs/diagrams/delivery.png) · [SVG 源图](docs/diagrams/delivery.svg) · [业务流程样例](assets/cards/05_WORKFLOW_TEMPLATE.md) · [审核规则示例](assets/cards/03_TEMPLATE_REVIEW_ARTIFACT.md)

**如果台账在报告签核后被更正，会发生什么？** 假设原始记录从 90 分钟改为 80 分钟。系统需要区分原始资料变更、事实重新确认和正式材料修订。

1. [M22 事实引擎](specs/modules/M22_事实引擎.md)标记受影响的依赖。新值先作为候选，保留旧值、原始出处和更正记录。若旧事实被撤销，关联成果须复审。
2. [M23 编写引擎](specs/modules/M23_编写引擎.md)基于新确认的快照生成受影响章节的修改建议。应用前展示差异并检查基础版本，保留人工锁定段落。若编辑期间有人改过正文，不能覆盖对方的修改。
3. [M24 审核引擎](specs/modules/M24_审核引擎.md)重新核对材料、事实和模板版本。旧签核只适用于原版本，修订件需要重新审核及相应的独立签核。
4. [M25 成果交付](specs/modules/M25_成果交付.md)在出件时再次检查签核、引用和实时权限。通过后登记文件摘要与版本，后续下载仍须授权。

## Agent 反馈与持续评测

如果顾问指出“系统把计划停机当成总停机”，这条反馈首先成为待复现的问题。只有经过验证与审批的改动，才能进入指定 Agent 的新版本。

<details>
<summary>展开评测闭环设计图与说明</summary>

![从反馈复现与归因，经基线对照、回归测试、灰度观察到策略回滚](docs/diagrams/evaluation.png)

[高清图](docs/diagrams/evaluation.png) · [SVG 源图](docs/diagrams/evaluation.svg) · [评测设计](specs/10_TEST_EVALUATION.md) · [M26 评测引擎](specs/modules/M26_评测引擎.md) · [M27 可观测性](specs/modules/M27_可观测性.md)

| 阶段 | 需要回答的问题 |
| --- | --- |
| 复现与定位 | 解析时丢了表头，检索选错了行，上下文截掉了单位，还是模型把局部值当成总量？ |
| 提出候选 | 若原因是切片丢失表头，能否只改变表格切片策略，固定其余配置以便比较？ |
| 对照评测 | 按客户、文档族和时间分组去重，隔离调优集、验证集、不可见留出集与回归集。固定发布清单、数据摘要及判定规则 |
| 回归与审核 | 比较证据支持、事实准确性、应拒答场景、延迟与成本。安全与审核约束逐项验证，模型评审需经 M03 并由人工校准 |
| 发布与观察 | 私有改动只更新指定 Agent。公共能力变更须覆盖所有受影响的使用方。灰度回归失败时停止扩大范围，按授权回滚到合法版本 |

没有样本的评测记为 `NOT_RUN`，失败样本保留在统计分母中。用户纠错不会直接修改正式知识、长期记忆或已签核材料。

</details>

## 研发导航

| 想了解的内容 | 入口 |
| --- | --- |
| 业务范围与样例 | [产品需求](specs/01_PRD.md) · [样例资产卡](assets/cards/) · [模块规格](specs/modules/) |
| 接续开发 | [研发规则](AGENTS.md) · [Codex](CODEX_START.md) · [CodeBuddy](CODEBUDDY_START.md) · [当前交接](execution/HANDOFF.md) |
| 13 阶段、78 个工作包、156 步 | [执行规则](execution/EXECUTION_RULES.md) · [研发顺序](execution/DEVELOPMENT_SEQUENCE.md) · [执行图](execution/EXECUTION_GRAPH.json) |
| 150 项需求与 368 项验收用例 | [需求](execution/REQUIREMENTS.json) · [追踪矩阵](execution/TRACEABILITY.md) · [用例定义](execution/TEST_CASES.json) · [用例目录](execution/TEST_CASE_CATALOG.md) |
| 质量与验收 | [评测](specs/10_TEST_EVALUATION.md) · [工程与运维](specs/11_ENGINEERING_OPERATIONS.md) · [缺陷](execution/DEFECTS.md) · [企业输入与批准](execution/ENTERPRISE_INPUTS.md) |

接续已有仓库时，先核对 Git 改动、台账和证据，再按执行图选择工程前置条件已满足的最早步骤。仅在首次解压原始启动包时给静态校验命令加 `--initial`。[冻结清单](PACKAGE_MANIFEST.sha256)用于校验文件完整性。规格冲突先登记缺陷，变更须经责任人批准并同步追踪关系。

开发使用虚构或获授权的样例。真实客户资料、数据外发、付费 API、试点及生产部署均需相应授权。静态自检、工程门禁、真实业务验收和生产批准分别记录。
