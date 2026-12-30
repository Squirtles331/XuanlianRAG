# S03 智能体执行、事件续读和人工待办（2026-12-29）

V3.0，WP-022、023，STEP-043 至 STEP-046。实现 2941477，整改及实际验证 c8ec168。工程前置 STEP-032、038、040、042、026 已满足，见 [S02](../20261229-s02-a4fd64b/report.md)、[注册表](../20261229-s03-36442f3/report.md)、[任务](../20261229-s03-6e3139e/report.md)和[恢复](../20261229-s03-28c00f5/report.md)。R-022、023 的实现在 src/industrial_ai/runtime/agent_runtime、runtime/task_engine/{service,worker,events,human}.py、interfaces/{human_actions,run_events}.py、bootstrap/agents.py 及 migrations/versions/0010_agent_execution.py。

[逐项命令及结果](results.json) 的 SHA256 为 00e80423096f9ce2632d2cb639a19374963ae30727ba1af1372c15e078ca2e46。Windows，Python 3.14.5，隔离 PG 16.14、Redis 5.0.14.1。虚构租户、签名和本地请求记录器，未外发数据。迁移 0009 → 0010 并回退再升级，运行详情额外绑定项目、主体、用途和输入输出摘要。用例命令、版本、耗时、节点、制品、日志和 JUnit 摘要详见逐项记录，以下复验均为退出 0。

|用例|轨道与断言|结果|
|---|---|---|
|TC-022-POS|OFFLINE，test_wp022_schema、test_wp022_contracts，输入输出、引用、版本和统一运行范围|PASS|
|TC-022-NEG|OFFLINE，test_wp022_schema，嵌套非法字段、权限覆盖、超限、时区、会话和类型拒绝|PASS|
|TC-022-CONTRACT-1|CONTRACT，test_wp022_execution，独立、工作流、子运行、不同画像和记忆范围、策略绑定、网关请求、取消与部分输出。test_wp022_journal 另在 PG 验证回滚、会话和撤权|PASS|
|TC-023-POS|OFFLINE，test_wp023_sse_cursor、test_wp023_human_policy，根运行游标、决策与一次性凭证|PASS|
|TC-023-NEG|OFFLINE，test_wp023_sse_cursor、test_wp023_human_policy、test_wp023_human_scope，非法序列、歧义、错误摘要、越权自报和过期|PASS|
|TC-023-INTEGRATION-1|INTEGRATION，test_wp023_sse_pg、test_wp023_human_decisions，真实 ASGI 断流和 PG 续读、过旧重置、并发消费、取消、超时、历史审计和失败回滚|PASS|
|TC-023-SECURITY-2|SECURITY，test_wp023_sse_revocation、test_wp023_human_scope_pg，身份、租户、角色、输入及关联对象撤权、不可见旧待办和空闲流|PASS|

## 失败与修复

DEF-012 的授权反例发现历史待办关联对象被撤权时仍返回事件。新增逐条对象版本及读取权检查。重放时隐藏非指派角色的待办标识。DEF-013 的首轮全量 PG 组 236 通过、1 失败，已有会话令降级保护拒绝整库回退，详见 previous_failures。保留该保护，改为 tests/integration/test_pg_persistence.py 为每例新建专用命名空间，移除原公共表清理，实测回退期间表消失及再次升级。四例专项复测及新一轮全套回归通过。

## 门禁与限制

离线组 1426、PG 组 237，共 1663 项通过，零失败、零跳过。锁、构建、Ruff、格式、mypy 90 个文件、中文注释、架构、密钥、证据、静态自测、92 个包许可证及 SBOM 均通过。行覆盖 93.94%，分支 85.99%。授权、旧 CAS、预算、对账、联合发布覆盖未达到建议值。未执行在线漏洞查询或远程 CI。

两包工程通过。SSE 每条复查授权，空闲一秒复查、十五秒心跳，历史缺口使用 reset.required。断流经 ASGI 模拟，未演练物理断网。人工决定只处理运行待办，一次性凭证由可信上游交付，不能替代正式审核。下一项 STEP-047 准备纵向验收。容器、真实企业身份、模型与审批仍需独立证据。
