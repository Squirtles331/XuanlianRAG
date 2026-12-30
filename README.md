# <img src="docs/brand/xuanlink.svg" width="420" alt="玄链知库 · XuanLink">

**简体中文** | [English](README_EN.md)

**玄链知库（XuanLink）** 是一款集 **企业级知识库、智能体（Agent）和可视化工作流（Workflow）** 于一体的 AI 应用平台，帮助企业集中管理分散的业务知识，将团队积累的专业经验转化为可复用的智能助手和业务流程。

企业可以将制度文件、产品手册、项目文档和业务报表整理成专属知识库，从内部知识问答起步，逐步为客服、销售、运营等团队构建各自的智能体。遇到方案编写、项目复盘等多步骤任务，还可以通过工作流把资料检索、数据分析、内容生成和人工审核串联起来。

- **企业级知识库，让答案有据可查**　借助检索增强生成（RAG），员工用自然语言提问，就能从有权访问的文档和表格中查找答案。点击引用即可查看对应版本的原文，核对具体的制度条款或报表单元格。

- **智能体，让同一套知识服务不同岗位**　基于同一份产品手册，客服助手可以查找操作步骤，售前助手可以对照客户需求起草方案。每个智能体都能独立配置提示词、模型、检索策略、技能与工具，也可以与其他智能体分工协作。

- **可视化工作流，让重复任务按规则执行**　在画布上组合知识检索、智能体调用、条件分支、并行处理和人工确认等 20 种节点。例如，生成方案前先检查资料是否齐全，缺少信息时请负责人补充，资料齐全时生成草稿并提交审核。

- **权限与版本管理，让知识按需共享**　企业可以按项目和角色划分资料的访问范围。智能体接手任务后仍受用户权限约束，调用外部模型前还需单独核验外发授权。文档更新后，历史引用保留原来的版本信息，便于审核和追溯。

## UI 展示

[![知识库问答与原文引用](docs/previews/knowledge-qa.png)](docs/previews/knowledge-qa.png)

[![文档切片预览](docs/previews/document-chunks.png)](docs/previews/document-chunks.png)

[![跨文档事实核对](docs/previews/fact-review.png)](docs/previews/fact-review.png)

[![可视化工作流编排](docs/previews/workflow.png)](docs/previews/workflow.png)

[![报告版本对比](docs/previews/revision-diff.png)](docs/previews/revision-diff.png)

## 功能概览

<table>
  <thead>
    <tr><th width="104">领域</th><th>功能要点</th></tr>
  </thead>
  <tbody>
    <tr><td><strong>企业知识库</strong></td><td>按企业、项目和个人管理资料空间，控制文档的可见范围。文档更新后，历史引用仍指向原版本。</td></tr>
    <tr><td><strong>知识问答</strong></td><td>选择知识库提问，在同一会话中追问或回看历史。点击引用即可核对原文、文档版本和片段位置。</td></tr>
    <tr><td><strong>智能体</strong></td><td>为不同岗位配置模型、提示词、知识库和检索策略。每个智能体都可以独立评测、发布和回滚。</td></tr>
    <tr><td><strong>多智能体协作</strong></td><td>主智能体拆分任务，多个智能体并行处理后汇总结果。关键结论冲突时，保留各方依据供人工核对。</td></tr>
    <tr><td><strong>可视化工作流</strong></td><td>在画布上组合 20 种节点，编排条件分支、并行任务和人工确认。常用步骤可保存为子流程。</td></tr>
    <tr><td><strong>技能与工具</strong></td><td>将业务方法封装为可复用的技能。智能体调用已注册的工具时，系统校验参数、权限和预算。</td></tr>
    <tr><td><strong>记忆管理</strong></td><td>按用户、项目和智能体隔离记忆。用户可查看、更正或撤回已确认的长期记忆。</td></tr>
    <tr><td><strong>资料分析</strong></td><td>对照多份文档提取关键字段，核对统计范围、单位和口径。标出缺失值和冲突项，供负责人确认。</td></tr>
    <tr><td><strong>编写与审核</strong></td><td>按模板起草文档，逐段比较修订并锁定内容。正式发布前核验版本、引用和独立审核人的签核。</td></tr>
    <tr><td><strong>权限与审计</strong></td><td>检索、资料共享和任务委派均需校验权限。向外部模型发送资料前单独核验授权，保留审计记录。</td></tr>
    <tr><td><strong>评测与监控</strong></td><td>对比检索质量、引用准确性、响应时间和模型用量，结合任务记录和调用链定位问题。</td></tr>
  </tbody>
</table>

### 组件与格式

<table>
  <thead>
    <tr><th width="104">组件</th><th>选型与格式</th></tr>
  </thead>
  <tbody>
    <tr><td><strong>文档解析</strong></td><td>PDF（文本层）、Word（DOCX）、Excel（XLSX）、CSV、TXT、Markdown</td></tr>
    <tr><td><strong>模型服务</strong></td><td>大语言模型（LLM）、向量嵌入（Embedding）、重排序（Rerank），通过统一网关调用获准的外部服务</td></tr>
    <tr><td><strong>检索引擎</strong></td><td>PostgreSQL 精确匹配与全文检索、Qdrant 向量检索，支持混合检索和重排序</td></tr>
    <tr><td><strong>工作流节点</strong></td><td>知识检索、智能体调用、多智能体协作、条件分支、并行与合并、人工确认、审核、子流程等</td></tr>
    <tr><td><strong>文档导出</strong></td><td>Markdown（MD）、Word（DOCX），区分草稿与正式版本</td></tr>
  </tbody>
</table>

## 架构设计

[![玄链知库架构图。工作台通过 Java 接入 Python 服务，模型调用经过统一网关，业务记录、缓存、向量索引与文件分别存储](docs/diagrams/platform-overview.svg)](docs/diagrams/platform-overview.svg)

在目标架构中，Web 工作台通过 Java 接入层访问 Python 服务。智能体和工作流共享知识库检索服务，任务引擎统一管理任务委派、流程执行和中断恢复。调用外部模型前，统一网关核验外发授权与预算。

<details>
<summary><strong>知识库问答</strong> · 文档入库与引用核验</summary>

**本机问答**在已授权的资料中按中文关键词和编号检索原文，不调用模型。例如，搜索 `HR-001 年假` 时，系统将 `HR-001` 作为完整的检索词，与“年假”一起参与匹配。结果按命中词数排序，每个片段都保留文档版本和行号。

**检索增强生成（RAG）** 的设计要求每条引用都指向本次检索到且用户有权查看的原文。

1. **解析与切片**　按章节、段落和表格切分文档，为每个片段记录版本与原文位置。长表分段时保留表头、单位和行列位置。
2. **混合检索**　先限定可见资料范围，再并行执行编号精确匹配、全文检索和向量检索。合并排序后，从同一版本的原文补回表头、单位和章节。
3. **生成与核验**　模型依据检索结果生成带引用的回答，系统逐项核对数值和单位。遇到相互矛盾的记录，列出各自的出处，交由负责人确认。

![资料经过解析、切分和索引后，问答服务按权限检索、组装上下文并校验引用](docs/diagrams/rag.png)

</details>

<details>
<summary><strong>多智能体协作</strong> · 任务委派与汇总</summary>

主智能体只向获准的专业智能体分配任务。子任务受父任务的权限、预算与截止时间约束。任务引擎统一维护运行状态，遇到关键事实冲突时保留双方证据，交由负责人确认。

![主智能体分派任务，问答、事实核对和编写智能体分别提交带依据的结果](docs/diagrams/agents.png)

</details>

## 主要功能展示

以下用三个虚构的业务场景展示平台的功能设计。

### 知识库问答与原文引用

**点击答案中的引用，直接核对原文。** 新同事想知道加入项目需要谁确认。问答助手从协作指南中找到对应条款，标注文档版本和章节。打开引用后，侧栏会高亮显示相关段落。

[![知识库问答示例，协作指南第 4 节说明加入项目的申请由项目负责人确认](docs/diagrams/feature-knowledge-qa.svg)](docs/diagrams/feature-knowledge-qa.svg)

### 多智能体协作

**让不同助手并行核对需求和交付范围。** 项目交接时，两个智能体分别查阅客户需求清单和项目范围说明。只有需求清单提到历史附件，汇总时便将这一项标为待确认，并保留两份资料的出处。

[![两名助手对照项目资料，交付清单草稿将历史附件标为待负责人确认](docs/diagrams/feature-agent-team.svg)](docs/diagrams/feature-agent-team.svg)

### 可视化工作流

**让每次项目复盘都能沿用同一套流程。** 在画布上连接知识检索、条件判断、智能体和人工审核节点。周报和会议纪要齐全时，编写智能体按模板起草报告。缺少资料时，流程等待项目成员补充并确认，再继续编写。

[![项目复盘工作流，资料齐全时起草报告，缺项时转交人工补充，草稿提交人工审核](docs/diagrams/feature-workflow.svg)](docs/diagrams/feature-workflow.svg)

## 技术栈

<table>
  <thead>
    <tr><th width="68">组件</th><th>技术选型</th><th>主要用途</th></tr>
  </thead>
  <tbody>
    <tr><td><strong><a href="web/frontend/README.md">前台</a></strong></td><td>Vue 3、TypeScript、Vite、Pinia</td><td>知识库问答、智能体配置和工作流编排</td></tr>
    <tr><td><strong><a href="web/admin/README.md">后台</a></strong></td><td>Vue 3、TypeScript、Arco Design Vue</td><td>组织权限、租户套餐、系统配置和数据分析</td></tr>
    <tr><td><strong>接入层</strong></td><td>Java 17、Spring Boot、ContiNew Starter</td><td>身份校验、权限检查和请求转发</td></tr>
    <tr><td><strong>业务服务</strong></td><td>Python 3.14、FastAPI、Pydantic</td><td>提供检索、智能体协作和任务管理接口</td></tr>
    <tr><td><strong>数据访问</strong></td><td>SQLAlchemy、Psycopg、Alembic</td><td>访问数据库、管理事务和迁移表结构</td></tr>
    <tr><td><strong>业务数据</strong></td><td>PostgreSQL</td><td>保存权限、文档版本和任务状态，提供全文检索</td></tr>
    <tr><td><strong>向量检索</strong></td><td>Qdrant</td><td>索引文档向量，按语义相似度检索片段</td></tr>
    <tr><td><strong>异步任务</strong></td><td>Celery、Redis</td><td>调度和执行后台任务，传递队列消息</td></tr>
    <tr><td><strong>对象存储</strong></td><td>S3 兼容存储、Boto3</td><td>保存原始文档和导出文件</td></tr>
  </tbody>
</table>
