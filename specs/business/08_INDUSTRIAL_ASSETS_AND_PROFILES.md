# 工业领域公共能力库与智能体个性化策略
## 资源分层
|层|内容|升级规则|
|---|---|---|
|平台公共层|模型网关、任务、检索算子、上下文、权限、评测、公式运行器|代码版本经公共回归，安全修复强制停用旧缺陷能力|
|工业公共层|MES/ERP/WMS/QMS/设备/工艺术语、通用字典、模板骨架、行业知识|行业负责人审查、来源/有效期、显式订阅|
|企业/项目层|客户已有系统、产线数据、诊断方法、企业指标、合同/交付标准、项目资料|限制授权，严禁自动共享或脱敏假定|
|Agent私有层|Prompt、query rewrite策略、混检权重/k、rerank topN、父子片段/上下文slot、模型profile、记忆、技能/审核补充、专有评测集|独立实验/发布/回滚；使用公共引擎但不强制同一参数|
同一文档可在经授权的安全域内共享解析产物、切片、向量，但**切片策略不同需要独立chunk_set，embedding模型/维度/输入内容不同需要新space，使用权独立验证**。Agent A与B都可使用公共RAG引擎，A面向政策条款（exact/词法、章节父块优先），B面向设备资料（型号及数值混合、表格父块优先）。A的方案未经B评测不升级B。若A改进能普适，提交公共能力变更申请，对消费者矩阵回归、灰度并显式升级，保留旧版本运行能力。只允许白名单可覆盖项，安全硬门禁不在覆盖清单。
## I01–I12资产字典
|ID|资源|必须字段/审批方|使用限制|
|---|---|---|---|
|I01|术语|key,名称/别名,行业/适用范围,定义,来源,版本|同词异义按场景|
|I02|专业事实字典|subject,attribute,data_type,unit,period,required_evidence,critical,conflict_rule|AI仅候选|
|I03|指标公式|formula key,input units,denominator rule,period,precision,source,approved revision|Decimal，本地确定性计算，缺数不得置零|
|I04|业务规则|when/then受控DSL, severity, scope, evidence, owner|不可自由执行代码|
|I05|技能|skill ref/version,适用条件,输入/输出,风险,评测|M19注册|
|I06|工具|tool ref/version,作用域,权限,副作用,恢复|M20注册|
|I07|诊断评估方法|维度、题项、评分/聚合、证据门槛、等级、版本、适用行业、批准人|无真实授权不得宣称按官方标准认证|
|I08|材料模板|type,sections,required facts,layout,format,approval|正式件采用已批准版|
|I09|审核规则|rule_key,grade,trigger,location,blocking,required_signer,version|AI不代签|
|I10|案例|来源/授权/脱敏/适用场景、证据、版本|不可泄漏客户数据|
|I11|数据集|dataset ref,来源/许可/标注/复核/分组/holdout|M26拥有结果|
|I12|优化策略|agent scope,base profile,changed params,eval evidence,rollback,approval|私有→共享需全消费者回归|
## 业务模型与术语
诊断项目必须明确企业/工厂/车间范围和基准期；系统现状、设备联网、工艺、主数据、计划排程、生产执行、质量、仓储、运维、数据治理、能源、安全等维度按正式方法配置。状态未知/证据不足单列“不足以评估”，不贴合无依据等级。问题：现象、影响、依据、原因假设、证据状态、建议、优先级依据、责任及实施约束。规划：目标、建设项、依赖、先后顺序、预期改善假设、资源条件、风险，责任人确认。
OEE演示（非公司正式口径）：可用率=运行时间/计划生产时间；性能率=理想周期*总产量/运行时间；质量率=良品数/总产量；OEE=三者乘积。同一统计边界与单位，缺时间/分母0→不可计算；>100%不静默截断，提示口径异常；最终实际公式须客户/行业负责人确认。设备联网率、数据采集覆盖率、数字化工序覆盖率也需定义分母设备范围/统计期/排除项，不能拿演示口径作为实际验收。
专业事实最小字段：subject_id/type、attribute_key、scope、period、value/type/unit、nature(observed/declared/computed/estimate/unknown)、dictionary_revision、evidence(locator/hash/version)、source_time、author、confirmed_by/at、status。相同语义键不同值为冲突候选；同源重复聚合，不默认最新为真；正式材料固定FactSnapshot，已撤销事实需重新审核。模型只能建议、不自行批准。
## 样例与评测
资产卡位于assets/cards，仅示范；真实企业指标/模板/规则/资料/问卷/样例由企业负责人在S00登记；批准前实业务评测BLOCKED。知识问答不能仅做关键词命中：原问题与改写都召回，dense+词法+exact、RRF、rerank、父块回填后每项定位原版；知识冲突说明不同时间/版本/客体。材料按事实快照+证据生成计划，候选Patch应用前校验base_revision、权限和编辑锁；正式稿记录审核签核和文档hash；仅评价语言流畅不足以验收。
