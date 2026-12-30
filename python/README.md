# Python 知识库与多智能体服务

[返回平台首页](../README.md) · [模块规格](../specs/modules/) · [当前交接](../execution/HANDOFF.md) · [三端接口约定](../docs/architecture/api-contract-kb.md)

Python 服务使用 FastAPI 和 Celery，27 个逻辑模块共享一个工程和一份 [uv.lock](uv.lock)。[源码](src/industrial_ai/) 包含 API、工作进程与调度入口。[迁移](migrations/) 与 [alembic.ini](alembic.ini) 共同管理数据库版本。

## 启动与配置

下列命令均在仓库的 `python/` 目录运行。使用 Python 3.14 和 uv，首次同步会在本目录建立 `.venv/`。IDE 请选择这个虚拟环境，将工作目录设为 `python/`。

```sh
uv sync --locked --python 3.14
uv run --locked pytest tests/unit/test_health.py -q
uv run --locked uvicorn industrial_ai.bootstrap.app:create_app --factory --host 127.0.0.1 --port 8000 --no-access-log
```

默认测试环境使用内存 SQLite 和内存消息代理。访问 [存活探针](http://127.0.0.1:8000/healthz) 和 [数据库就绪探针](http://127.0.0.1:8000/readyz) 检查启动结果。

[配置入口](src/industrial_ai/bootstrap/settings.py) 优先读取进程环境变量，也可读取工作目录的 `.env`。在本目录启动时不会自动加载仓库根的 `.env`。沿用旧的本机配置时，可在确认配置用途后用 `uv run --env-file ../.env` 显式加载。保持凭据和私有登记在版本控制之外。

- `INDUSTRIAL_ENVIRONMENT` 默认值为 `test`。其他环境必须显式提供 `INDUSTRIAL_DATABASE_URL` 和 `INDUSTRIAL_BROKER_URL`。
- 本机知识库联调需要 Windows。按[开发约定](../docs/adr/ADR-KB-0208-workspace.md)准备受限的临时委派登记，在进程环境中设置 `INDUSTRIAL_ENVIRONMENT=dev`、`KB_DEV_ENABLED=true` 和本机绝对路径 `KB_DEV_REGISTRY_PATH`。仅绑定回环地址，使用单进程且关闭热重载。
- [Java BFF](../java/README.md) 单独管理浏览器凭据及其到 Python 的委派。两端按同一主体和有效期核对，缺少登记时保持开发功能关闭。

## 父子切片与原文定位

在目录、解析和清洗修订均已就绪的 PostgreSQL 环境中，由受信工作进程调用 [build_chunker](src/industrial_ai/bootstrap/knowledge.py) 和 [consume](src/industrial_ai/knowledge/chunking/service.py)。消费清洗成功事件或异常已阅事件时仍需核验原主体权限。待复核、要求更正和撤权的原版均不能继续生成切片。

默认策略按 UTF-8 字节数保守计量。父片目标 1200、子片目标 400、目标重叠 12%。完整量值和合并行组优先，超过目标标记为 `OVERSIZE`，不可拆片段超过 8192 字节时整单返回 `DOC_LIMIT`。策略合同沿用 `m14.1`，分段规则 `boundary_revision=2` 参与集合编号。已有初版记录保留原编号，通过同一策略参数和原集合编号读取，不用新规则重建旧集合。

使用受权的 `GET /api/v1/documents/{document_id}/chunks` 查询。必须提供 `version_id`。查询只读，不启动切片、索引或发布。

| 目的 | 查询参数 |
| --- | --- |
| 查看子片 | 默认 `kind=child`，可传 `parent_id` 限定所属父片 |
| 从子片回查父片 | 传回 `chunk_set_id`，指定 `kind=parent`，将子片的 `parent_id` 作为 `chunk_id` |
| 继续翻页 | 保持版本、集合、层级和筛选条件，将 `next_cursor` 作为 `cursor`。单片查询不接收游标 |

响应提供集合的父片数、子片数和筛选后的总数。单页默认 20 条，最多 100 条。定位数据较大时会提前换页，单片始终完整。`spans` 中的 `start/end`、`clean_start/clean_end`、`raw_start/raw_end` 分别是片内、清洗字段和解析原字段的字符区间，从零开始，右端不包含。块序号与格序号从一开始，展示用分隔符不属于原文。表格重复引用依然指向提供表头、单位或数据行的原始位置。

## 向量索引与代际切换

需先具备 [0015 索引结构](migrations/versions/0015_index_generation.py)及下节的墓碑和对账表、经批准的远端 Qdrant、外部嵌入画像和真实审批端口。[索引装配](src/industrial_ai/bootstrap/indexing.py)提供 `build_indexed_catalog` 和 `build_indexer`。默认启动不会连接这些服务，也不会自动建库、外发或发布。已有外部发布记录切换到本地绑定前需单独核对，迁移不回填历史审批。

1. 受信工作进程用 [GatewayEmbeddings](src/industrial_ai/bootstrap/index_embeddings.py) 绑定单一模型画像和安全域。票据加载器逐批核实委派、租约、根预算归属和智能体白名单。只有 D1、D2 在明确获准时才能经 M01、M02、M03 外发。供应商未回传修订号时依赖画像中固定的已观测修订。
2. 调用 [IndexService](src/industrial_ai/knowledge/indexing/service.py) 的 `consume(event_id, checkpoint=...)` 处理切片完成事件，或以精确原版、切片集合和稳定的 `request_id` 调用 `build`。授权复用仅限同一集合、子片、输入摘要和向量空间的已核验旧代。只将向量及定位元数据写入 Qdrant。主库保存投递意图、向量回执及词法索引。若有意图却没有确定的模型回执，先对账，禁止自动重发计费请求。
3. 用 `inspect` 查看候选，调用 `reconcile` 独立翻页核对主库子片和目标点，统计缺失、孤儿、重复及不一致，抽查首、中、尾的检索可见性。完整核验失败会阻止该代际继续使用。中断不登记成功，也不自动删除或修复点。
4. 发布或切换已核验候选时，向 `POST /api/v1/documents/{document_id}/reindex` 提交 `Idempotency-Key` 请求头和 `version_id`、`expected_revision`、`target_generation_id`。服务端复核审批并再次全量对账，随后在同一主库事务更新文档与活动代际。冲突或失败时保留原绑定。此接口不触发嵌入调用。

`lexical` 只查询当前仍获授权且已发布的代际，使用 PostgreSQL 的 `simple` 词典和原样子串匹配，返回子片、父片引用和分数。它不提供中文分词或跨空间回退。

## 索引修复与删除

目录使用 [0016 墓碑及原件处置表](migrations/versions/0016_projection_tombstone.py)，维护工作进程另用 [0017 对账游标和明细](migrations/versions/0017_index_repair.py)。`build_index_maintenance` 需要带会话保持的 PostgreSQL 连接、受信身份、目录、远端目标、实时授权、处置批准端口和正数 `orphan_delay`。维护每个并行批次至少需要一个保持会话的连接和一个业务事务连接，连接池还需为租约检查等操作预留容量。事务级代理不能承载会话锁。所有投影写入方必须遵守同一代际的串行规则。

[IndexMaintenance](src/industrial_ai/knowledge/indexing/maintenance.py) 由 M09 受信工作进程调用，`checkpoint` 必须在任务取消、超时或租约丢失时抛错。默认启动不会安排周期任务或自动批准删除。

| 场景 | 调用与结果 |
| --- | --- |
| 指定代际对账 | `scan(document_id, version_id, chunk_set_id, generation_id, request_id=..., checkpoint=...)` 按页提交主库与目标游标。中断后复用请求号，版本变化后停用旧任务。 |
| 周期清扫 | 遍历 `sweep(document_id, version_id, chunk_set_id, request_id=..., checkpoint=...)`。每轮分配新请求号，按构建序号扫描该集合已完成的代际。 |
| 撤销或删除 | 原有撤销接口处理单版，整份删除处理所有原版。主库在同一事务登记高版本墓碑和逐版 `knowledge.retired` 事件，立即阻断读取。工作进程遍历 `scan_retired(event_id, checkpoint=...)`，覆盖未发布及构建中断的代际。历史补录和周期复扫使用最新墓碑号并显式传入新的 `request_id`。 |
| 修复执行 | `PENDING` 指向 `knowledge.index_repair` 事件。调用 `consume(event_id, checkpoint=...)`。无墓碑的孤儿需等到 `not_before` 再独立回源。审批端口按主体、原版、代际、具体差异、保留与依赖校验真实批准。未知回执先回读。 |
| 结果核对 | `report` 保留初扫结果，`completed_count` 记录已确认动作数，`final_report` 保存写后全量复查。墓碑清理以目标数量为零判定。只有 `DONE` 表示本轮闭合，`BLOCKED` 须查明差异后另起一轮。 |

维护只使用已确认的主库向量，缺失集合可在获准补写时重建。主库回执损坏、点号与归属冲突或未授权时停止。清理按点号和完整载荷限定范围，不删除集合。备份恢复后，先在隔离环境核对主库和原件，重放当前撤销与删除，再做新一轮双向清扫。目标端不可见不能单独证明所有副本和备份已擦除。

撤销保留原件。整份删除且保留期届满后，只有具备处置能力的存储端口才可由 `Catalog.purge_retired_blob(tombstone_id, authorize=...)` 清理原件。批准端口还须核实合法保全、跨模块引用和当前工作权。本机隔离存储清空正文后保留与处置意图绑定的零字节标记，丢失、异常副本和内容不符均阻断。未登记上传对象继续使用 `collect_orphans` 的宽限期和引用复核。

## 混合检索

STEP-085 的入口为 [build_retriever](src/industrial_ai/bootstrap/retrieval.py)。受信工作进程按本次运行装配服务，调用 `retrieve()` 得到 [RagResult](src/industrial_ai/knowledge/rag/contracts.py)。默认应用没有新增公开查询接口，不会自动启动外部模型。

| 由服务端提供的输入 | 约束 |
| --- | --- |
| 运行与问题 | `RunContext`、同一主体的 `PgAccess`、`AgentRegistry`、已接入索引审批的目录、`policy` 和 M09 的 `checkpoint`。`read_question(conn, run)` 必须先核实任务和会话归属，再返回固定的 `Question`，包括对象号、版本、分级、原问及可选的受信改写。 |
| 检索画像 | 智能体固定的 `retrieval_profile` 清单配置符合 `RetrievalProfile`，必填 `space_id`。默认 `hybrid`，可显式发布 `dense` 或 `lexical`。中文词表用 `dictionary`，单向同义改写用 `synonyms` 的词对。每个智能体可以固定不同词表、策略和候选数。 |
| 知识范围 | 每个直接依赖的 `knowledge_generation` 清单固定 `knowledge_space_id`、`document_id`、`version_id`、`chunk_set_id`、`generation_id`、`space_id`。同一查询最多 128 个原版，必须属于同一向量空间。撤权、墓碑、审批过期或切换代际均会阻断旧引用。 |
| 向量能力 | 稠密或混合模式需要 `QdrantProjection`、[GatewayQueryEmbeddings](src/industrial_ai/bootstrap/index_embeddings.py) 和 M09 的 `begin(run, "query_embedding")`。查询按问题独立授权，票据核对根运行、用途、智能体、输入摘要及批准集。原问和改写在一个已计入预算的动作内提交，结果未知时先对账。 |

[查询规划](src/industrial_ai/knowledge/rag/planning.py) 保留原问，最多接纳三条改写。受保护的编号、条款、日期、量值及单位须逐项保留。词法按已发布词表最长匹配，未分词中文按连续字面检索。混合模式并行执行稠密和 PostgreSQL 全文、精确检索。每路最多取 40 个不同子片，同一路多个改写命中只计一次。[RRF 融合](src/industrial_ai/knowledge/rag/fusion.py) 按各路名次累加 `1 / (60 + rank)`，同分按子片编号排序，最多交付 40 个候选。

仅当混合画像指定 `lexical_fallback_ref` 且 `approve_fallback` 在交付前确认相应评测和审批仍有效时，可重试的向量服务故障才允许退回词法结果，并标记 `LEXICAL_FALLBACK` 及原因。权限、主库、分级、预算、回执不确定和索引漂移均不能据此放行。

返回前对所有命中回查主库和原件。自 STEP-087 起，所有画像均要求 M01 对每个命中子片按切片 ID 和集合版本明确授予读权。仅有文档权限的旧配置需要补充授权，任一分支包含无权子片时整次拒绝。输出含各路分数、耗时和名次，原问及改写仅供本次授权工作使用，禁止将完整结果写入日志。空结果为 `NO_EVIDENCE`，不得据此生成答案。

## 重排与父片回填

STEP-087 复用 `build_retriever(...).retrieve()`。旧画像未配置重排字段时仍只交付融合候选，不会外发子片。启用时要同时提供发布配置和本次运行的受信能力。使用 `RetrievalProfile.to_manifest()` 生成清单配置。配置模式须逐项声明以下顶层字段并禁止局部覆盖，不能嵌套成 `rerank` 对象。

| 配置 | 调用约束 |
| --- | --- |
| 检索画像清单 | 用 `rerank_profile_id`、`rerank_profile_revision` 固定重排模型。默认 `rerank_candidate_limit=40`、`rerank_top_n=10`，实际数量受候选数限制。默认 `rerank_required=true`，重排失败即阻断。`rerank_fill_parents=false` 可只交付子片。 |
| `build_retriever(..., evidence=...)` | 传入 [EvidenceBindings](src/industrial_ai/bootstrap/evidence.py)。`EvidenceBudget.token_limit` 为本次预留的正文额度，`required_terms` 可指定必须出现的原样字面。后续编排还需单独预留指令、工具、引用包装、输出及安全余量。 |
| 外发与结算 | M09 用 `begin(run, "rerank")` 登记独立动作。[GatewayReranker](src/industrial_ai/bootstrap/reranking.py) 通过 M03 调用已批准的外部模型。工作票据绑定输入摘要、根运行、用途、模型和每个对象版本的批准。只发送原问和有权外发的子片，不发送父片、标题、定位或权限信息。未知费用保留对账，检索器不重发。 |
| 逐片权限 | M01 按切片 ID 和 `str(chunk_set_id)` 版本核验读权。先验证子片，重排后再对入选结果逐项授权父片。父片缺权时只取有权的子片。授权服务故障、撤销、代际变动或主库损坏均中止。 |
| 可选降级 | 只允许 `rerank_required=false` 且指定独立的 `rerank_rrf_fallback_ref`。在外发前因分级或 `may_send` 明确禁止发送，或重排服务不可用时，由 `approve_rrf` 按本次运行、画像和失败原因核验评测与批准。通过后按原 RRF 名次取前列，标记 `RERANK_RRF_FALLBACK`。实际网关的权限、预算和未知结算错误必须阻断。 |

[重排](src/industrial_ai/knowledge/rag/ranking.py) 校验返回数量、零基下标范围、唯一性及有限分值。原始融合顺序保留在 `candidates`，实际前列、分数来源、降级原因和耗时见 `ranking`。后续只能使用 `outcome=EVIDENCE` 时 `ranking.passages` 中的证据号，不能把其余命中当作可引用正文。

[证据选择](src/industrial_ai/knowledge/rag/evidence.py) 按 UTF-8 字节保守计量，先满足必要字面，再最大化入选命中覆盖，优先保留排名靠前的命中，有余量时补全父片。同父命中合并名次，完全相同的正文只计一次并保留独立出处和最严分级。每条引用保留原版、切片集合、代际、章节、页码或表格坐标及原版、清洗版、片内的字符半开区间。预算或必要字面无法满足时返回 `NO_EVIDENCE` 和具体警告。字面出现不能证明事实成立。

## Context 槽位与预算

STEP-089 的工作进程入口为 [ContextAssembler](src/industrial_ai/bootstrap/context.py)。将实例的 `assemble` 绑定到 `RuntimePorts.assemble`。已声明 `context_profile_ref` 的修订必须返回匹配的计量结果。需要知识证据时，调用一次 `build_retriever(..., evidence=...).for_context()`，将结果传入同一运行的 `retrieved`。后续复核只回读主库，不重新执行外部检索或重排。普通 `retrieve()` 仍按原接口返回结果。

| 输入 | 约束 |
| --- | --- |
| M04 直接依赖 | `context_profile` 的顶层配置必须指定正整数 `expected_output`、`safety_margin`。默认要求证据，超额时请求澄清。允许配置 `require_evidence`、`overflow`（`clarify` 或 `split`）、`max_batches`（默认 8，最多 16）。 |
| 指令和工具 | `prompt_revision` 提供 `instructions` 和 `classification`。每个 `tool` 提供已登记的 `input_schema` 和 `classification`，仅发送资源名、版本及受限输入结构。任务、工具返回、证据、记忆等均在用户消息的数据区，不能授权工具执行。 |
| 模型 | `model_profile` 清单中的 `profile_id` 和整数 `revision` 与传入的 M03 对话画像匹配，画像须有窗口、批准用途、提供商和与目录目标一致的 `api_endpoint`。已计量消息固定画像并发送 `max_tokens`。改用其他模型前必须重新规划。 |
| 任务与来源 | `read_sources` 先核对当前权限、归属、确认状态和有效期，再返回 `ContextSources`。独立任务使用 M09 输入引用和内容摘要。检索问题按对象号、版本绑定。一般来源只能提供事实、会话、记忆、工具返回、示例。证据由 [M16 适配器](src/industrial_ai/bootstrap/context_evidence.py) 提供，默认全选为必需，可用 `required` 指定必需证据号，用 `conflicts` 列出冲突组。必需字面和冲突来源不可省略。 |
| 外发与工作权 | `checkpoint` 核对租约、委派和取消。`read_grants` 从主库为每个实际外发的对象版本返回独立批准。M01 复核读权、外发权、用途、目的地和整批最高分级。普通通道禁止 D3、D4。M03 在发送前再次按任务版本检查批准，重试也要复核来源。 |

[规划器](src/industrial_ai/knowledge/context/planner.py) 取模型输入硬上限和「窗口减输出预留及安全余量」的较小值。按最终请求的 UTF-8 字节数保守估算输入，包含指令、任务、工具结构、消息包装、模型名、转义和引用，另给本地输出结构留量。按必需、相关、可选顺序选择完整槽位，省略时给出警告。冲突证据保留各版本，原文坐标与摘要只存于受信批次的引用表。持久记录只取 `batch.usage` 中的计数、摘要、类别及警告，不能记录整个计划或来源。

`plan()` 返回 `READY`、`SPLIT` 或 `CLARIFY`。分批时重复固定输入、必需事实和全部冲突项，单条必需证据放不下时返回澄清。只有完整单批可由 `assemble()` 直接交付。多批需由 M09 分别调度和批准，不能只发首批。[费用预检](src/industrial_ai/bootstrap/context_budget.py) 按有效价格和画像上限读取父预留，不扣款、不锁定余额。实际预占和结算由 M03、M02 完成。

## 引用核验与会话问答

问答发布须绑定知识空间、检索画像和要求证据的上下文画像。将 [answer_schema()](src/industrial_ai/contracts/qa.py) 同时用作发布的 `output_schema` 和受控输入的 `expected_schema`。输入的 `payload.question` 须为 1 至 2048 个字符的非空问题，与本轮检索原问逐字一致。给 `ContextAssembler` 提供同一运行的 `retrieved` 和原文目录 `catalog`。引用格式指令纳入预算。检索和重排如需计费，由 M09 单独调度，禁止借一次问答动作追加调用。

[核验器](src/industrial_ai/knowledge/context/answers.py)只接受本批实际发送的证据。模型返回 `outcome` 和 `claims`，每条断言包含 `text` 和非空的 `citations`。引文须携带原样的 `evidence_id` 和连续的 `quote`。引文重复时必须同时给出 `start` 和 `end`，按该片段的 Unicode 字符从零计数，左闭右开。

- `ANSWER` 按断言核对引文、数字和常用单位。[原文回查](src/industrial_ai/bootstrap/citation_sources.py)复核原件、处理版本、切片摘要和字符映射。服务端生成展示编号，`AgentResult.citations` 只列实际使用的证据，`citation_details` 按编号保留版本、片段和原文位置。字面吻合不能证明语义支持，结果带 `SEMANTIC_SUPPORT_UNVERIFIED`，不作单位换算或事实确认。
- `CONFLICT` 至少引用两个不同的证据号，已标记的冲突来源须全部列出。证据不足时可返回 `{"outcome":"NO_ANSWER","claims":[]}`。检索确认没有证据时直接拒答，跳过回答模型。
- 引用核验失败或输出截断时丢弃候选正文，保留已有费用回执并标记部分结果。非流式结构化问答遇到 `finish_reason="length"` 时，即使 JSON 完整也不交付。缺少可靠用量时保留预占、转入待对账并返回 `EFFECT_UNKNOWN`，不自动重试。撤权、版本变化、预算不足及依赖故障单独报错。提交前在 M09 事务内复核已使用资料的访问权。

[会话接口](src/industrial_ai/interfaces/qa.py)沿用运行接口的鉴权。两个 POST 都要求 `Idempotency-Key`，时间字段须包含时区。

| 请求 | 入参与结果 |
| --- | --- |
| `POST /api/v1/sessions` | 提交 `agent_id`、`release_id`、`purpose`、`expires_at`，返回会话编号和版本。 |
| `POST /api/v1/sessions/{session_id}/messages` | 提交相同的智能体、发布和用途，另附已登记问题的 `input_ref`、`input_digest` 和不晚于会话到期时间的 `deadline`，返回 202 和 M09 运行回执。 |
| `GET /api/v1/sessions/{session_id}/messages` | 以 `agent_id`、`release_id`、`purpose` 查询。默认最近 20 轮，`limit` 取 1 至 50，下一页将 `next_cursor` 作为 `cursor`。 |

历史查询需将 [HistoryReader](src/industrial_ai/bootstrap/qa_history.py) 绑定至 `ExecutionBindings.history`，提供当前目录、策略、受控输出读取和派生来源授权。只读取已成功提交的完整问答。任一轮的输入输出摘要、权限、原版或索引代际失效时整页拒绝交付。历史不会自动进入后续模型请求，需要时由受信来源按权限选取会话槽位。

## 开发验证

仓库级工具读取根目录的规格、执行台账和历史证据。工程级工具在本目录读取 Python 源码和依赖锁。

```sh
uv run --locked python ../tools/validate_starter.py --self-test
uv run --locked python ../tools/check_evidence.py
uv run --locked ruff check --config pyproject.toml src tests tools migrations ../tools
uv run --locked ruff format --check --config pyproject.toml src tests tools migrations ../tools
uv run --locked mypy
uv run --locked python tools/check_comments.py
uv run --locked python tools/check_architecture.py
uv run --locked python tools/check_secrets.py
uv run --locked pytest -q
uv build --wheel
```

默认 pytest 选择离线测试。独立运行完整 Windows 回环测试和数据库集成测试时，请按 [CI 分组](../.github/workflows/ci.yml) 与[交接说明](../execution/HANDOFF.md)准备环境。迁移与集成测试只能指向独占、可清空的测试实例。确保 `INDUSTRIAL_DATABASE_URL` 与 `INDUSTRIAL_TEST_PG_URL` 指向同一个测试库，`INDUSTRIAL_TEST_REDIS_URL` 指向专用 Redis。避免加载常用开发环境的连接配置。
