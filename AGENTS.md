# AGENTS.md — 工业Python智能体 V3.0 自主研发规则
此目录从零研发；不读取或兼容V2旧规格。执行本文件、README、specs全套、execution执行图/需求/测试和当前阶段。CodeBuddy与Codex同一基线。用户实际授权开发时按阶段开发Python，不交计划替代代码。不得越出项目修改Java/Vue或其他仓库。
## 1. 强制系统边界
- 单Python项目，模块化单体27模块，FastAPI+PG+Redis/Celery+Qdrant+S3候选基线，Python3.14优先验证，若实测不兼容落3.13并记录ADR。所有AI模型（含embedding/rerank/OCR/VLM/Judge）调用审批外部API，统一M03及M01/M02；禁止本地模型/权重/隐式推理/生产mock。
- 固定P0范围、20节点、有界多Agent协同。工作流DSL无任意执行，自定义节点为已审核注册executor。M09唯一运行权威；M07编译/M08决策/M10协同计划不得重造状态。PG事实/版本/额度/权限/运行真源，Redis/向量派生；对象字节独立一致性。
- 全链路可信身份、委派取交、ACL、外发授权、安全分类、预算；实时权限优先于固定release。无原文/secret进日志。任何审批、真实客户资料、付费API、生产部署和外发需实际授权。未经批准不运行。不可代签、伪造企业方法/评分/标准或数据。
- 事实候选与确认分开，未知非0，数字单位证据、材料CAS保留人工作业、正式出件必须中央审核门禁与真实签核。图中删审核节点也不能发布正式件。候选patch及debug不写生产知识记忆或正式成果。
## 2. 开始及连续执行
先完整读 README、AGENTS、所有specs、execution/EXECUTION_RULES.md、EXECUTION_GRAPH.json、REQUIREMENTS.json、TEST_CASES.json、ENTERPRISE_INPUTS.md、LEDGER/HANDOFF，逐段读取避免上下文截断。新解压运行 python tools/validate_starter.py --initial --self-test，已有项目省略--initial并先核对实际项目状态。仅静态通过不是产品验收。
按图最早E满足步骤，从STEP-001开始。实施步骤→测试验证→缺陷整改复测；每次使用真实可运行代码和实际命令，代码/迁移/用例和证据持久化，不能只写Markdown、框架空壳、mock演示。E=工程前置，真实外部验证是独立轨，缺授权/数据标BLOCKED，不冻结无依赖安全工作。遇到实现缺陷自主定位修复，不每阶段询问。若涉及必要业务裁决/真实验收/外发/收费/生产/破坏性改变，清单说明后请求负责人，不自行批准。
工作包E通过需本包全部engineering_required Case实际PASS、当前证据和必要审批逻辑演练已验证；所有正式轨真实PASS才完整VERIFIED。阶段真实不足保持未完成。高风险失败、关键数据一致性/权限/审核问题禁止继续依赖。测试轨/Case/Gate 状态各自记录，禁止用Step的状态代替Case实际证据。正式技术准入→真实试点批准→真实试点及结果→独立生产批准→实际部署另需授权。禁止反向互为前置。
## 3. 编码质量
所有新增修改Python模块、公开类/方法/函数，以及关键私有逻辑使用**中文多行Docstring**；复杂算法、事务、权限、异常、恢复、幂等和副作用使用连续中文#解释原因、约束和风险。不能用无意义注释/伪三引号或注释掩盖空实现。见specs/11_ENGINEERING_OPERATIONS.md。S01实际实现AST+tokenize检查及失败fixture、CI lint/types/import架构/lock/secret/supply chain/SBOM/test/coverage/evidence门禁，禁止禁用测试来通过。这些工具和运行命令须经真实验证。
## 4. 状态、缺陷和交接
execution/LEDGER.json为唯一状态台账，原规格和执行图冻结；每步记录路径、commit、命令、退出码、环境、证据、缺陷和复测。Case不可只凭日志文字通过；actual evidence 指向不可随意覆盖记录。修改代码/依赖/配置/数据集/manifest需评估哪些旧证据失效，重开测试/门禁。阶段报告按 REPORT_TEMPLATE.md生成新报告文件；实际失败不要隐藏。更新 HANDOFF.md，列下一可执行step、阻塞输入、受影响tests和恢复命令。真实状态未知保持NOT_RUN/BLOCKED。
## 5. 安全工作方式
先检查Git/已有用户改动，不破坏与本任务无关文件，不未经批准重置分支、执行破坏性迁移、生产故障注入、部署或导出真实客户材料。实验使用虚构或明确授权fixture；真实收费API仅获批限额；不能把token/secret存文档或提交。新增依赖核对官方版本、许可、兼容、供应链。只执行用户授权的开发范围，有真正需决策的阻塞才询问，进度报告已执行证据、当前状态、风险和下一步，不重复输出整个规格。
