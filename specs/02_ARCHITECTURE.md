# 总体架构与工程研发基线
## ADR 决策
- ADR01 一个模块化单体，部署API及多队列Worker、scheduler/reconciler独立进程，同一代码库。同一虚拟环境/依赖锁；以后按性能需求拆服务，不为每个Agent立项目。
- ADR02 Python 3.14候选，实际兼容验证不通过则3.13；S00确定版本、OS、轮子和CI矩阵，记录ADR、失败证据及锁文件，不能假定所有库已兼容。FastAPI/Uvicorn/Pydantic2/pydantic-settings、HTTPX、SQLAlchemy2/Psycopg3/Alembic、PostgreSQL、Redis/Celery、Qdrant、S3兼容、uv。选择同步或异步DB统一一种事务实现并显式处理SSE异步桥接；每并发任务独立session。禁止网络调用在事务锁中。Celery late ack仅对幂等任务、按实际broker验证visibility timeout并按短步骤执行，不以broker状态为真。
- ADR03 本地确定性解析与公式允许；所有LLM/Embedding/Reranker/OCR/VLM/Judge等模型统一外部API，禁止权重、推理/训练/隐式模型下载。M03 provider adapters可适配OpenAI兼容或非兼容协议，不能假设所有协议相同。
- ADR04 PG唯一权威（资源、权限、版本、运行状态、事实、费用、事件、索引元数据），对象存储是实际文件字节存储，Qdrant/FTS派生检索，Redis缓存/通知/队列传输非真源。原始MES/ERP业务数据在原系统权威；合同、保留、权限由企业政策决定。
- ADR05 工作流自研受控DSL→编译IR→纯ready决策→M09持久任务。可评审引入LangGraph/LangChain Core在有界Agent节点内辅助，不允许第二套全局运行时或重复记忆。无任意eval/exec。
- ADR06 PG FTS不是BM25；中文分词、exact编号、词法与向量融合需基准测试；不默认ES/Neo4j/Milvus/Kafka；有测量证据后独立决策。
- ADR07 共享能力引擎+专业资产+私有profile，独立版本、版本依赖固定及受控升级。安全权限、发布封禁实时校验。生产禁mock。
- ADR08 测试先行，质量门禁从S01落地，架构、权限、真实API、证据、人审分别验；缺真实数据/API不阻断无依赖工程但阻断实际生产放行。
- ADR09 文档候选库：pypdf/pdfplumber/python-docx/openpyxl/Pillow/CSV；Pandas仅复杂表格、可选。pytest/pytest-asyncio/pytest-cov/Hypothesis/Ruff/mypy/pre-commit/pip-audit/Locust/OTel/Prometheus/Grafana为候选；S00核查版本许可、官方文档、依赖锁、安全和基准。此处不是已安装实测结论。

## 源码目录
```text
src/industrial_ai/
  bootstrap/              # composition root, process entrypoints
  interfaces/{api,events,cli}/
  contracts/             # stable schemas, ports and events
  application/           # application-level composition using ports
  platform/{security,resources,model_gateway,releases}/
  runtime/{agent_registry,agent_runtime,workflow_definition,workflow_engine,task_engine,collaboration}/
  knowledge/{catalog,parser,cleaning,chunking,indexing,rag,context}/
  capabilities/{memory,skills,tools}/
  industry/assets/
  engines/{fact,writing,review,artifact}/
  agents/{master,smart_factory}/
  quality/{evaluation,observability}/
  infrastructure/        # shared adapters (db, object storage, queue, telemetry)
  common/                # IDs, typed errors, time, serialization; no business
assets/{industry,prompts,templates,workflow_templates}/
configs/ migrations/ tests/{unit,contract,integration,e2e,security,recovery}/
evaluations/{datasets,profiles,judges,reports}/ scripts/ deploy/ docs/
```
复杂模块内部 domain/application/ports/adapters；轻量模块可简化但保持依赖方向。
- Domain只依赖标准库/公共值对象及纯契约；不访问HTTP、ORM、Celery、模型SDK。应用服务通过port注入，adapters实现。API controller只验证输入/身份、调用应用服务，不能直接查业务repo或provider。bootstrap装配所有。
- 共同依赖 contracts/common；任何跨模块交互必须显式contract，DTO禁止嵌入ORM，repository作用域化；禁止使用共享全局session/当前租户变量和隐式单例。模块不直接import其他模块adapter/private agent。
- 模块表依赖表示能力合同，不等于源码import或一律工程开始条件。M03/M04网关绑定，M06/M09运行，M08/M09计划/调度，M10/M06委派通过ports+command；依靠先合同后实现消除循环。未实现节点在注册表明确disabled，不返回fake成功；S10启用全部P0节点。M26/M27在早期建立探针测试骨架，S11完善。
- M05拥有Agent定义、M04联合发布和当前绑定；M07编译，M08调度决策不写状态，M09唯一运行状态；M10协同关系/计划不存重复任务状态。M11知识元数据、M01权威授权；M22事实、M23材料、M24审核、M25发布签核检查各自唯一。M02唯一额度账，M27不另算钱。M19技能、M20工具、M21工业资产只引用其他模块资源。
- 每种跨边界输入均含受信principal或授权引用、trace、root/run、release、scope、deadline、schema_version，执行端仍要校验身份及版本。全链路可取消，禁任意数据透传黑板。
- 运行队列 Interactive/Workflow/Ingestion/Artifact/Eval/Maintenance，独立并发/限流/优先级与背压；API不等待长任务；scheduler不长期持锁；worker崩溃可恢复。热路径监控，配置化限额。环境dev/test/evaluation/staging/prod分离。
## 参考AGI-saber
参考已提供AGI-saber-main源码的设计，不复制其Go代码、不引入其项目为依赖、不声称运行验证。
|源码观察（相对原仓库）|吸收|改进|
|---|---|---|
|internal/application/chat/runtime_graph.go、replanner.go|图式拓扑层并发、重规划|工作流编译+不可变IR，动态计划只能在已授权节点，统一持久状态、恢复|
|internal/infrastructure/llm/llm.go|统一普通/快/流/embedding调用习惯|明确模型种类、provider协议、预算、外发；生产拒绝mock回退|
|internal/domain/promptctx/assembler.go|SourceRegistry、Slot预算|真实/保守Token计数、授权血缘、必需证据不可裁掉|
|internal/domain/rag/hybrid.go|混合检索、RRF、重排序|PG词法/精确+Qdrant，独立profile、严格ACL/索引代际、引用核验|
|internal/infrastructure/persistence/memorytx/repository.go、internal/application/memoryprojection/|权威更新+Outbox事务、异步投影|per-target收据、版本栅栏、延迟对账、删除墓碑|
|internal/infrastructure/projection/versioned/projector.go|version/content hash|读取后写入不能视为原子CAS；单writer/目标CAS并发验证|
|internal/application/memoryreconcile/reconciler.go|双侧对账与修复|RunOnce示例只读首批并按页比较；本设计全量分页、孤儿二次回源、墓碑及重放|
|internal/infrastructure/persistence/snapshot/snapshot.go、internal/interfaces/http/handler/handler.go|快照/SSE|细粒度step checkpoint，PG seq、重连及授权|
|internal/application/skill/service.go、internal/application/chat/tool_registry.go|技能、工具注册|版本、schema、权限、风险、幂等、准入及独立评测|
