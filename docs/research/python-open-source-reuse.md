# Python 开源选型与迭代方向

**先让基础版可用，再根据使用反馈选择改进项。** 这份调研覆盖玄链知库 V3.0 的 [M01–M27](../../specs/03_MODULE_MAP.md)，为基础版可用后的迭代提供备选方案。首次整理于 2026-12-30，执行规则见 [AGENTS.md 第 2.1 节](../../AGENTS.md)。

基础版按现有执行图推进，能满足当前需求的实现继续使用。例如，优先让用户能在授权资料里提问、找到依据并核对原文。无需为了图谱检索提前安装 LightRAG 或重做索引。文中的候选不增加 P0 功能、前置条件或验收项。

### 基础版可用后，哪些反馈值得跟进

以下是供选型时参考的例子，具体优先级取决于实际反馈和评测。每次先复现一个问题，用同一组样本比较现有方案和候选方案，再决定是否采用。

| 观察到的问题 | 先排查什么 | 可能的迭代方向 | 如何判断有用 |
|---|---|---|---|
| PDF 报表里数字与表头错位 | 检查原页坐标、合并列和跨页表头 | 用 pdfplumber 对照无框表格提取 | 对比单元格、数字、单位和原文位置 |
| 业务别名经常搜不到 | 检查词典、分词和精确检索 | 用 RapidFuzz 生成别名候选，或用 BM25S 做离线对照 | 比较 Recall@20，同时检查相近型号有没有误匹配 |
| 答案需要串联多份资料，经常漏掉中间依据 | 先定位漏在解析、召回还是上下文裁剪 | 在权限一致的小范围资料上对照 LightRAG | 比较证据完整性、撤权效果、延迟与模型成本 |
| 复杂工作流的变量依赖报错难以定位 | 用最小流程复现，查看变量来源和合并条件 | 评估 NetworkX 的支配关系算法 | 检查提示能否指出问题分支和来源节点，合法并行和可选分支仍能通过 |
| 审核时难以发现某个指标或引用被修改 | 核对章节、事实、引用的稳定编号 | 用 DeepDiff 对照结构差异，按需补充段落高亮 | 检查数值、单位和引用变更能否逐项定位 |

## 一、模块开工时怎么选

1. **说明要解决的问题。** 从模块规格和本包用例中提取输入、输出、必须保留的行为与失败条件。检查已有代码、[直接依赖](../../python/pyproject.toml)和[锁文件](../../python/uv.lock)，找出具体缺口。
2. **检索官方仓库。** 用能力名称和 Python 关键词在 GitHub 搜索，例如 `workflow DAG immediate dominators language:Python`。查看发行标签、变更记录、测试、维护响应和已知问题。对照官方仓库与 PyPI，确认包名、来源和许可证。只搜索公开术语，不提交内部代码、日志或业务样本。
3. **按能力做决定。** 现有实现已足够时，记录结论即可。当前确需补齐的能力，能直接复用就调用公开接口，跨模块时通过项目端口适配。不能直接使用时，定位相关函数和测试，记录算法、边界条件及不适用原因，借鉴思路并按项目契约独立编写。无合适候选时保留检索结论。
4. **验证后再采用。** 用虚构数据验证正常、异常和权限边界，检查 Python 版本、目标系统、传递依赖、许可证、漏洞、遥测、联网及模型下载行为。按实际改动运行合同、集成和回归测试，更新锁文件、SBOM 和相关证据。遵循[工程门禁](../../specs/11_ENGINEERING_OPERATIONS.md)及[执行规则](../../execution/EXECUTION_RULES.md)。

### 选型记录模板

每个模块开发前先在 GitHub 按当前需求检索，在已有工作包记录中简记结论。下表按需填写，暂缓的候选只需说明何时值得再看。工程、用例和验收状态仍由 [LEDGER.json](../../execution/LEDGER.json) 管理。

| 记录项 | 写什么 |
|---|---|
| 任务与范围 | 日期、模块、工作包、需求或用例、已有能力及缺口 |
| 检索与来源 | GitHub 关键词、候选仓库、发行版本或提交、包名、许可和维护情况 |
| 选择与理由 | 沿用现状、直接复用、适配接入、参考源码自行实现、暂缓或无合适候选。列出取舍及参考文件、函数或测试 |
| 验证与风险 | 实际命令、环境、结果和证据位置，未验证事项，受影响的测试、外发和授权边界 |

## 二、按模块找可复用的包

**已引入**指项目已在 `pyproject.toml` 直接声明。标准库随 Python 提供。其他条目均为后续选型参考，表中给出包名或上游项目名。

### 平台、智能体、工作流和任务

| 模块 | 包或标准库 | 可以直接复用 | 项目保留的职责 |
|---|---|---|---|
| M01 安全与治理 | [`pyjwt[crypto]`](https://github.com/jpadilla/pyjwt) | 上游采用 JWT 时校验签名、签发方、受众和时效 | 等 IN01 明确身份契约，固定允许的算法和密钥来源。继续校验撤销、租户、角色、委派和资源权限 |
| M02 配额与费用 | [`decimal`](https://docs.python.org/3/library/decimal.html) 标准库 | 按价格版本进行十进制金额运算 | PostgreSQL 事务预占、父子额度、回执去重、未知费用对账 |
| M03 模型网关、M04 配置发布 | [`jsonschema`](https://github.com/python-jsonschema/jsonschema) | 用标准校验器对照结构化输出、配置和节点输入输出 | 先与[现有子集校验器](../../python/src/industrial_ai/platform/model_gateway/schema_validation.py)做差异测试。限制本地引用、正则和深度，错误脱敏，保留发布审批及版本固定 |
| M05 智能体定义、M06 智能体运行 | [`pydantic`](https://github.com/pydantic/pydantic) 已引入 | 定义强类型请求、结果和工具参数 | 发布绑定、权限交集、上下文和调用预算 |
| M07 工作流编译 | [`graphlib`](https://docs.python.org/3/library/graphlib.html) 标准库、[`networkx`](https://github.com/networkx/networkx) | 基础检环和拓扑排序用标准库。复杂分支用[支配关系](https://networkx.org/documentation/stable/reference/algorithms/generated/networkx.algorithms.dominance.immediate_dominators.html)判断必需变量的生产节点是否覆盖所有到达路径 | 固定同层顺序，校验节点类型、条件、合并、变量版本和审核约束。按项目语义处理可选分支 |
| M07 编译、M08 工作流执行 | [`jsonpointer`](https://github.com/stefankoegl/python-json-pointer) | 在已批准的 JSON 对象中按路径取值 | 先校验来源节点、字段白名单和访问范围，区分缺失与空值，不开放任意表达式 |
| M09 持久化运行、M10 多智能体协同 | [`celery`](https://github.com/celery/celery) 已引入 | 队列投递与工作进程 | M09 负责运行状态、租约、幂等、取消和恢复。M10 仅生成有界协同计划，共享内容需授权 |

### 知识库、检索和上下文

| 模块 | 包 | 适用场景与限制 |
|---|---|---|
| M11 资料空间、M15 索引 | [`boto3`](https://github.com/boto/boto3)、[`qdrant-client`](https://github.com/qdrant/qdrant-client) 已引入 | 复用对象存取与向量查询。资料发布、权限、索引代际和删除墓碑由主库判定，向量索引可重建 |
| M12 文档解析 | [`pdfplumber`](https://github.com/jsvine/pdfplumber) | 在[现有 PDF 解析器](../../python/src/industrial_ai/knowledge/parser/pdf.py)之外试验按文字对齐推断无框表格。用原页坐标、表头、单位和数值核对，扫描件仍走独立流程 |
| M12 文档解析 | [`openpyxl`](https://openpyxl.readthedocs.io/en/stable/)、[`markdown-it-py`](https://github.com/executablebooks/markdown-it-py) | 补查 Excel 日期、百分比和合并区域，解析 Markdown 标题、列表和表格。保留原始值、公式、缓存值与原文行号，避免格式转换改变证据 |
| M13 清洗、M16 检索、M21 工业公共资产 | [`rapidfuzz`](https://github.com/rapidfuzz/RapidFuzz)、[`pyahocorasick`](https://github.com/WojciechMula/pyahocorasick) | 前者筛选相似名称候选，后者批量匹配授权术语。查询规划仍须保护型号、条款、数值和单位，禁止根据模糊命中直接合并事实 |
| M14 父子切片 | [`langchain-text-splitters`](https://docs.langchain.com/oss/python/integrations/splitters/recursive_text_splitter) | 先对照中文标点和递归分隔算法。表格行组、父子同版、定位和稳定片段编号继续由项目维护 |
| M16 RAG 检索 | [`bm25s`](https://github.com/xhluca/bm25s) | 用相同中文分词和授权语料做 BM25 离线对照。保留[现有检索方案](../../specs/business/09_KNOWLEDGE_RAG_MEMORY.md)的全文、精确与向量三路融合，用评测判断收益 |
| M15 索引、M16 RAG 检索 | [`lightrag-hku`](https://github.com/HKUDS/LightRAG) | 以 `lightrag` 导入。可用 [`aquery_data`](https://github.com/HKUDS/LightRAG/blob/v1.5.8/lightrag/lightrag.py#L6263-L6272) 获取图谱候选，接入前需解决下文的权限和模型调用问题 |
| M14 切片、M17 上下文 | [`tiktoken`](https://github.com/openai/tiktoken) | 仅用于已验证编码匹配的模型。检查[编码文件来源](https://github.com/openai/tiktoken/blob/79dc2c0533685b893616c78160b5d9e40876e724/tiktoken_ext/openai_public.py)，防止运行时隐式联网。其他模型按已确认的计数方式或保守上界处理 |

**图谱检索的权限边界。** 假设公开资料和受限资料都提到同一台设备。合并后的实体摘要可能包含受限资料的内容，即使最后删去引用，摘要仍可能泄露信息。上游在 [`QueryParam` 源码](https://github.com/HKUDS/LightRAG/blob/df498b73c5f8717f5ec8dcc4adbc1c680a918d17/lightrag/base.py#L218-L238)中说明了过滤限制。只对访问范围一致的资料建图，检索前限定权限和发布代际，撤权时立即停用受影响结果。候选必须能回查已授权原文。抽取、关键词生成、向量化和重排均经 M01–M03，任何环节无法满足要求时只参考算法。

### 记忆、技能、工具和工业业务

| 模块 | 包或项目 | 复用方式与限制 |
|---|---|---|
| M18 记忆、M19 技能 | [Mem0](https://github.com/mem0ai/mem0)、[Agent Skills](https://github.com/agentskills/agentskills) | 参考下节的记忆变更与技能元数据校验。保留候选确认、项目隔离、技能注册、发布和撤回 |
| M20 工具 | [`mcp`](https://github.com/modelcontextprotocol/python-sdk) | 获准接入时只复用协议和消息结构。仅调用已审核注册的工具，逐次检查授权、参数、目标与预算。工具发现不授予执行权 |
| M21 工业资产、M22 事实、M24 审核 | [`pint`](https://github.com/hgrecco/pint) | 校验量纲和单位。可将 1500 W 换算为 1.5 kW，不能把功率 kW 直接换成电量 kWh。保留原始值、精度、统计口径和证据 |
| M22 事实、M23 编写、M24 审核 | [`deepdiff`](https://github.com/qlustered/deepdiff) | 以稳定编号对齐事实、章节和引用，标出版本差异。关键数值精确比较，冲突由负责人确认 |
| M23 编写 | [`diff-match-patch`](https://github.com/diff-match-patch-python/diff-match-patch) | 展示段落内的增删改。用户确认后检查基础版本、编辑锁和权限，禁止模糊补丁覆盖人工修改 |
| M25 成果交付 | [`python-docx`](https://github.com/python-openxml/python-docx) | 生成 Word 标题、段落、表格、页眉和页脚。实测中文字体、编号和模板。正式导出仍须中央审核门禁和真实签核 |

### 评测、测试与可观测性

| 模块 | 包 | 使用建议 |
|---|---|---|
| M26 评测 | [`ir-measures`](https://github.com/terrierteam/ir_measures) | 基于标注和结果编号离线计算 Recall@20、Precision、nDCG。单独统计无答案问题，空样本按规格记录 NOT_RUN |
| M26 评测及跨模块测试 | [`hypothesis`](https://github.com/HypothesisWorks/hypothesis) 已引入 | 用[状态机测试](https://hypothesis.readthedocs.io/en/latest/stateful.html)组合重复投递、租约过期、撤权、取消和迟到回执，验证同一副作用最多有效提交一次 |
| M26 评测及接口合同测试 | [`schemathesis`](https://github.com/schemathesis/schemathesis) | 从 OpenAPI 生成边界输入，仅在隔离测试环境和虚构数据上运行，限制有副作用的操作及报告内容 |
| M27 可观测性 | [`opentelemetry-sdk`](https://github.com/open-telemetry/opentelemetry-python) | 已引入 `opentelemetry-api`。结合[现有指标](../../python/src/industrial_ai/infrastructure/metrics.py)配置 SDK，限定低基数字段及获准的采集目标，不记录原文、提示词或密钥 |

## 三、不能直接引入时，源码看哪里

先定位要解决的具体问题，再阅读对应实现和测试。下列链接固定到调研时的版本或提交。记录可借鉴的原理、失败条件和适用范围，遵守上游许可，按本项目接口独立实现所需部分。

| 模块 | 上游源码入口 | 重点阅读和验证的问题 |
|---|---|---|
| M07、M08 工作流 | LangGraph [图编译](https://github.com/langchain-ai/langgraph/blob/1.3.6/libs/langgraph/langgraph/graph/state.py#L1133-L1185)与 [`prepare_next_tasks`](https://github.com/langchain-ai/langgraph/blob/1.3.6/libs/langgraph/langgraph/pregel/_algo.py#L391-L425) | 怎样从固定快照算出下一批可执行节点？M08 只返回决策，M09 统一提交状态 |
| M09 任务恢复 | Temporal [`Replayer.replay_workflow`](https://github.com/temporalio/sdk-python/blob/1.38.0/temporalio/worker/_replayer.py#L126-L149) | 如何用历史事件回放发现升级前后的决策差异？测试回放不能重复执行真实副作用 |
| M06、M10 委派 | OpenAI Agents SDK [`HandoffInputData` 和 `input_filter`](https://github.com/openai/openai-agents-python/blob/b6c10cae94e7f898c64b27e3418960606491012a/src/agents/handoffs/__init__.py#L73-L164) | 怎样区分会话历史和本轮结果？只向子任务传递必要的授权引用，重新核验委派范围和预算 |
| M18 记忆 | Mem0 [更新与删除历史](https://github.com/mem0ai/mem0/blob/01e71093f862b7a76d83384433f7be3a955da06e/mem0/memory/main.py#L2052-L2139) | 怎样记录变更前后值与删除事件？项目保留候选确认和撤回机制，撤权后禁止继续召回 |
| M19 技能 | Agent Skills [`validate_metadata`](https://github.com/agentskills/agentskills/blob/83021e2be457a9b6679148719c1f6074f0ad975e/skills-ref/src/skills_ref/validator.py#L104-L149) | 如何限制字段、标识和描述，集中返回校验错误？格式合法的技能仍须经过注册、授权与发布 |
| M16 检索融合 | Haystack [`DocumentJoiner`](https://github.com/deepset-ai/haystack/blob/v3.6.0/haystack/components/joiners/document_joiner.py#L58-L130) | 多路重复命中如何去重和排序？对照同一片段在原问和改写中多次出现的用例，保留逐片鉴权和版本核对 |

## 四、首次调研的依赖解析记录

2026-12-30 使用 `uv 0.11.20`，将 `python/uv.lock` 中来自公开 PyPI 的固定版本与下列 15 个候选一起输入 `uv pip compile`，只允许预构建 wheel。分别以 Windows 和 Linux 为目标，Python 均设为 [3.14.5](../adr/ADR-S00-001-python-baseline.md)。两次解析均返回 0。下表仅记录当时解析出的版本，后续选型需重新核查。

| 用途 | 当次解析的候选版本 |
|---|---|
| 身份、结构校验与工作流 | `pyjwt[crypto]==2.15.1`、`jsonschema==4.26.0`、`jsonpointer==3.13`、`networkx==3.7` |
| 文档、匹配与检索 | `pdfplumber==0.11.11`、`rapidfuzz==4.0.1`、`pyahocorasick==2.3.1`、`bm25s==0.3.18` |
| 工业事实与材料 | `pint==0.26.2`、`deepdiff==9.3.0`、`diff-match-patch==20241021`、`python-docx==1.2.0` |
| 评测、测试和可观测性 | `ir-measures==0.4.3`、`schemathesis==4.36.5`、`opentelemetry-sdk==1.46.2` |

**验证范围仅限依赖解析。** 未安装这些候选包，未做导入、业务功能、性能或安全验收。LightRAG 等未列入上表的项目不在这次联合解析范围内。采用时按实际工作包单独评估，避免一次性引入整张表。

例如，后续确需解决单位校验时，可在 `python/` 目录用 `uv pip install --dry-run --only-binary :all: pint` 预览当前环境的安装计划。确定采用后，用 `uv add pint` 声明运行依赖。仅供离线评测的包可放在开发依赖组，例如 `uv add --group dev ir-measures`。提交前核对 `pyproject.toml` 和 `uv.lock` 的差异，复核受影响用例及证据。
