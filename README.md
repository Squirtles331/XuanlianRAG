# 智能工厂 Python 多智能体企业级研发启动包 V3.0
本包是从零开发的完整研发启动基线，不是已开发应用。**不兼容或迁移任何旧版规格，不包含生产业务源码，不开发Java/Vue。** 核心：一套Python工程、27模块、多智能体独立迭代、可视化工作流后端协议、受控Master协同、统一外部模型网关、RAG/Context/Memory、工业专业资产、企业交付。
## 使用方法
1. 解压ZIP到目标Python工程根（空目录推荐）；如已有项目先备份并检查，不覆盖合法用户更改。AGENTS.md 为统一规则，CodeBuddy入口 CODEBUDDY.md。
2. 先执行 `python tools/validate_starter.py --initial --self-test`，仅验证这个规格包的静态完整性，不表示真实软件、模型、测试或部署已经完成。
3. 将 CODEX_START.md 或 CODEBUDDY_START.md 全部交给对应开发工具；要求它完整读取根规则和规格，从最早安全可实施STEP开始。按执行图自动持续开发，真正需要权限/批准时才询问。
4. 阶段S00选型审计、规格确认及输入登记；S01正式建工程。任何真实外发、付费API、客户数据、生产部署/试点先授权。缺输入的真实轨BLOCKED，继续安全的其他工作，不以fixture替代正式证据。
5. 每个工作包先实施再验证、整改复测；状态源 execution/LEDGER.json，证据存 evidence/，下一会话从 execution/HANDOFF.md 和实际Git恢复。首次启动时全部研发步骤NOT_STARTED，所有产品测试NOT_RUN。
## 目录
|位置|用途|
|---|---|
|AGENTS.md、CODEBUDDY.md、CODEX_START.md、CODEBUDDY_START.md|根研发规则及启动提示词|
|specs/01_PRD.md|完整业务PRD，B01–B18，8个业务主能力|
|specs/02_ARCHITECTURE.md、03_MODULE_MAP.md|总体架构、技术选型、工程分层、AGI-saber源码观察与27模块依赖|
|specs/modules/|27份模块详细规格|
|specs/contracts/|统一Agent/Workflow节点、运行协同、模型安全发布、数据一致性、HTTP/SSE协议|
|specs/business/|工业专业资产、私有优化策略、知识RAG/Context与Memory|
|specs/10_TEST_EVALUATION.md、11_ENGINEERING_OPERATIONS.md|评测、测试、编码注释、CI、运维与灾备|
|execution/EXECUTION_GRAPH.json|13阶段78工作包156步、依赖/门禁唯一真源|
|execution/DEVELOPMENT_SEQUENCE.md、phases/|可读研发顺序及每阶段实施/测试/验收|
|execution/REQUIREMENTS.json、TRACEABILITY.md|150项需求（54模块+18业务+78工作包控制）及追踪|
|execution/TEST_CASES.json、TEST_CASE_CATALOG.md|368项验收/测试用例，含20节点专项；不是已执行脚本|
|execution/LEDGER.json|初始步骤、测试轨、门禁、企业输入、部署状态|
|execution/EXECUTION_RULES.md、ENTERPRISE_INPUTS.md、REPORT_TEMPLATE.md、HANDOFF.md、DEFECTS.md|执行调度、人审输入、证据和缺陷闭环|
|assets/cards/|工业/Agent/评测样例资产卡，不代表企业正式数据|
|tools/validate_starter.py、PACKAGE_MANIFEST.sha256|规格静态校验工具及冻结文件hash|
## 冲突裁决
本包无历史基线叠加。强制安全、中央正式成果门禁、权限撤销与数据真实性不可被可配置流程覆盖。业务范围由PRD，合同/权威由specs/contracts及模块职责，总体架构由ADR；执行顺序/门禁/用例映射由JSON，实际状态只看LEDGER和真实证据。文字与JSON不一致先登记缺陷，不任意调整验收；规格修改需责任人批准、更新manifest和所有追踪，未决定时隔离相关工作。
