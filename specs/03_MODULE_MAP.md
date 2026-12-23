# 27模块职责与依赖总览

|模块|名称|目录|主阶段|能力合同依赖|
|---|---|---|---|---|
|M01|安全与治理|platform/security|S02|—|
|M02|资源配额与费用|platform/resources|S02|M01|
|M03|模型网关|platform/model_gateway|S02|M01,M02,M04|
|M04|配置与发布|platform/releases|S02|M01|
|M05|智能体定义与注册|runtime/agent_registry|S03|M01,M04|
|M06|智能体运行|runtime/agent_runtime|S03|M01,M02,M03,M04,M05,M09|
|M07|工作流定义与编译|runtime/workflow_definition|S04|M01,M04,M05|
|M08|工作流执行|runtime/workflow_engine|S04|M07,M09|
|M09|任务与持久化运行|runtime/task_engine|S03|M01,M02,M04|
|M10|多智能体协同|runtime/collaboration|S05|M05,M06,M07,M08,M09|
|M11|知识目录与资料空间|knowledge/catalog|S06|M01,M04|
|M12|文档解析|knowledge/parser|S06|M01,M11|
|M13|数据清洗|knowledge/cleaning|S06|M11,M12|
|M14|父子切片|knowledge/chunking|S06|M12,M13|
|M15|向量索引与对账|knowledge/indexing|S06|M03,M09,M11,M14|
|M16|RAG检索|knowledge/rag|S07|M01,M03,M11,M15|
|M17|上下文编排|knowledge/context|S07|M01,M02,M03,M16|
|M18|记忆引擎|capabilities/memory|S07|M01,M03,M09,M15,M17|
|M19|技能引擎|capabilities/skills|S08|M01,M04,M05|
|M20|工具引擎|capabilities/tools|S08|M01,M02,M04,M09|
|M21|工业公共资产|industry/assets|S08|M01,M04,M11,M19,M20|
|M22|事实引擎|engines/fact|S09|M01,M03,M11,M16,M21|
|M23|编写引擎|engines/writing|S09|M03,M17,M21,M22|
|M24|审核引擎|engines/review|S09|M01,M03,M21,M22,M23|
|M25|成果交付|engines/artifact|S09|M01,M04,M21,M23,M24|
|M26|评测引擎|quality/evaluation|S11|M01,M03,M04,M05,M16,M18,M20,M21,M22,M24,M25|
|M27|可观测性|quality/observability|S11|M01|

能力合同依赖不等价源码直接import。跨模块运行使用端口及M09命令，S02模型网关先实现M04发布绑定port，S02末完成联合发布；M26/M27基础在S01即开始。实际开发依赖只由execution/EXECUTION_GRAPH.json确定。
