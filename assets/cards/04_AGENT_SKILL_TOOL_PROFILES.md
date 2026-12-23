# Agent、Skill、Tool及策略卡（演示）
agent_key: smart_factory.qa；type: configured；input question+kb binding；output answer+citations；role: knowledge assistant；profile: QA_POLICY_DRAFT；retrieval=exact编号+词法+向量，k=60，rerank top10候选；memory=project/user只读已确认；models=批准外部profile引用（无真实key）；agent status=DRAFT。
agent_key: smart_factory.diagnostician；profile=DIAG_DRAFT；不同chunk策略/结构化事实/evidence槽优先；知识共享仅相同安全域且已授权；独立评测。Master计划候选仅批准的qa/extractor/diagnostician/planner/writer/reviewer release，max_children/depth/replan/budget受控。
SkillCard DIAG-EVIDENCE-CHECK: method=核对范围、周期、证据、缺数、冲突；input fact candidates; output missing/conflicts; side effects none; depends on approved dictionary; version draft; private/public scope; test positive/negative.
ToolCard READ-EQUIPMENT-SNAPSHOT: executor_key=approved registered adapter; input plant_id, period; output approved typed response; risk=read_only; credentials secret_ref; endpoint allowlist; deadline/permission; source system authority; expected actual integration IN07，缺接口真实轨BLOCKED。不得任意URL/SQL。
StrategyCard QA-CANDIDATE-A: base QA_POLICY_DRAFT；变更RRF/父块/Prompt版本；目标Hit@20/引用正确/成本；dataset、真实评测、消费者影响、灰度和回滚待填；不自动升级其他Agent。
