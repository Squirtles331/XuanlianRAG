# WP-047 记忆生命周期复核

2026-12-30 · S07 · STEP-093 和 STEP-094 · Codex 并行开发与主智能体集中集成测试

代码版本 `99678ac`，纯离线测试增量 `a7d50be`。在独立 093 树执行，迁移沿用 0018，Python 3.14.5 与虚构合成授权。3 项工程 Case 的本机检查点覆盖，正式开工、顺序集成和台账状态以组合树复核为准。真实 TC-047-MODEL-1 缺 IN02，保持 BLOCKED。未使用付费 API 和 Docker。

|Case|证据与结论|
|---|---|
|TC-047-POS|[离线](20261230-211502-392/wp047.txt) 的 registered_extraction_stays_a_candidate 覆盖会话、用户偏好、项目、长期记忆四种来源，不会直接生成已确认记录。extract_exact_field_and_cap_retention 覆盖字段精确定位和保留上限。|
|TC-047-NEG|[离线](20261230-211502-392/wp047.txt) 的 explicit_resolution_and_revision_required、candidate_rules_expiration_and_immutable_tombstone、routes_reject_untrusted_scope、scope_separates_every_identity_dimension 覆盖过期、冲突、更正、范围伪造、重复字段和未授权请求。模型回答不属于可登记的候选来源。|
|TC-047-SECURITY-2|[PG 16 项](20261230-211445-343/pgtest.xml) 验证多用户、租户、项目、会话、智能体、用途、候选冲突、撤回前版本、过期、最新策略、幂等与 Outbox。即使两个已签名的测试主体都具备相同来源和项目权限，也无法操作彼此的候选和记忆。|

**DEF-076** 源码复核发现策略调用期间若有新 ACL 版本插入，最初的行锁不能使其失效，凭据有效也不足以确认仍有项目操作权限。修复后在调用策略后或整页交付前再次查来源、内容和期限，事务提交前按原操作重新查项目授权。test_policy_upgrade_blocks_current_transaction 七个分支用独立连接在受权事务中变更 ACL，断言拒绝、命令数和事件数。没有将源码复核虚报为先前执行失败。

本次范围共 25 项通过，零失败、零跳过。见[离线命令及静态检查](20261230-211502-392/run.json)、[PG 环境和命令](20261230-211445-343/environment.txt)、[PG 输出](20261230-211445-343/pgtest.txt)、[原始与脱敏文件摘要](20261230-211445-343/digests.json)。在 python 目录将 PYTHONPATH 指向当前树 src，PG 使用独占测试库，pytest 的 -o 赋值整体引用。Starlette TestClient 提示 httpx 弃用。当前验证不代替 WP-048 的向量召回、权限过滤和删除对账。未扩大共享权限。2026-12-30 再查 [langgraph-checkpoint-postgres 发布记录](https://github.com/langchain-ai/langgraph/releases) 与[存储源码](https://github.com/langchain-ai/langgraph/blob/main/libs/checkpoint-postgres/langgraph/store/postgres/base.py)，仍采用模块 [3.3.1 选型记录](../../python/src/industrial_ai/capabilities/memory/README.md) 已说明的项目 PG 授权和事务投递，未引入新依赖。
