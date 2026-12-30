# 2026-12-30 知识与工业应用跨包演练

基线 e376fbc，仅组合树。未变更主入口、迁移、运行时权威或工程台账。

|边界|调用与限制|新增验证|
|---|---|---|
|093 → 095|召回使用 093 的逐项授权及整批交付前复查。上下文可能由外部事务直接调用，不能假设一定经过独立召回事务的提交检查。|早一项的来源、内容与项目 ACL 在最后一次策略回调期间失效，3 项 PG。|
|103、105 → 107、125|明确订阅、重放、读取和诊断均要在签核依赖回调返回后再次检查目录。回归通过不能延长专业签核有效期。|使用真实 PG 发布方法和资产包，4 项 PG。|
|121 → 131|在同一受权事务中以 workbench_source(workbench.correction, enrich) 装配 Ports.source。M06 校验纠错所属项目、反馈作者、回答和当前目标权限。enrich 仍须核实真实脱敏、共享许可、案例和目标版本。|验证原反馈身份、回答版本、错绑纠错与读中撤权，5 项 PG。|
|123 → 109|Analysis 将固定解析记录交给 M22 的 Claim、Evidence 与 FactCandidate.extract。提交候选和人工决策前比较完整 DocumentIR，避免同一原件摘要掩盖知识空间、原件引用或分级变化。|真实 M22 合同与精确值 4 项离线。|
|105、127 → 113|章节核准后复核模板，使用 M23 Outline 和 outline_draft 起草。写入外部对象前验证材料标识、首版和提纲，缺失值保留待补。|真实 MaterialIR、缺失值和撤签 3 项离线。|

首次 PG 7 项均暴露缺失拒绝，修复后合计 12 项 PG 通过。新增 7 项离线中修前 5 项失败，修改后相关包合计 150 项通过，包含这 7 项。静态检查通过。提交 96f3aa3、7e43143、c339276。运行命令和修前输出由协调端保存在 deliverables/python-compat/ca。授权和外部对象读取使用合成夹具，未运行 Docker、企业接口或模型，未进行正式集成。

本轮使用通用关键词查阅 [LangGraph 的 PG 存储实现](https://github.com/langchain-ai/langgraph/blob/main/libs/checkpoint-postgres/langgraph/store/postgres/base.py)、[发布记录](https://github.com/langchain-ai/langgraph/releases)、[Pydantic 模型校验](https://github.com/pydantic/pydantic/blob/v2.14.4/pydantic/main.py)与 [SQLAlchemy PG 方言测试](https://github.com/sqlalchemy/sqlalchemy/blob/rel_2_0_44/test/dialect/postgresql/test_compiler.py)。基于已有选型记录的 langgraph-checkpoint-postgres 3.3.1 不具备本项目的逐对象撤权和签核复查语义。复用已锁定的 Pydantic、SQLAlchemy 和 M01、M18、M21 已有授权端口，无新增依赖。
