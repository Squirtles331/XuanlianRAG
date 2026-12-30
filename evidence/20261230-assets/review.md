# WP-052 工业资产目录复核

2026-12-30 · S08 · STEP-103 和 STEP-104 · 代码 `3d6a33f`

独立 103 树在 Windows PowerShell 7.7、Python 3.14.5 上完成 26 项不同测试，18 项离线和 8 项本机 PostgreSQL 集成，零失败、零跳过。主智能体在专用测试库上执行迁移到 0024 和合并复测，合并复测包含相同的 18 项离线测试，计数已去重。仅使用隔离合成身份及审批夹具。未使用 Docker、付费模型或真实企业资料。

|工程 Case|对应检查和结果|
|---|---|
|TC-052-POS|[离线用例](20261230-211940-334/wp052.txt) 的 asset_kinds_and_fixed_identity 逐项验证 I01–I12，作用域、原件版本、卡片、依赖和业务修订变化必须更新批准摘要。bundle_and_duplicate_keys 核对按固定修订生成包清单，explicit_scope_and_digest 核对管理行版本变化不改变历史订阅。通过。|
|TC-052-NEG|[离线用例](20261230-211940-334/wp052.txt) 拒绝包中同名口径和未批准修订、同层和跨租户覆盖、不同语义键、缺少显式依赖、浮动引用及非法有效期。registration_rejects_runtime_and_approval 拒绝附带运行状态、自报审批和未知类别。通过。动态覆盖许可由下行真实事务另验。|
|TC-052-INTEGRATION-1|[PG 用例](20261230-211944-410/pgtest.xml) 的 public_scope_is_tenant_bound 在异租户具备同号资源授权时仍拒绝读取和枚举。draft_and_mismatched_approval 拒绝套用其他批准、引用草稿及签核失效。override_revoked_before_resolve_and_replay 核对同名公共层和项目层的覆盖许可撤回。published_dependency_and_revoke 核对固定订阅、幂等、旧版本 CAS 和来源撤权。dependency_revoked_during_review 四个分支核对依赖撤权后拒绝读取、生成模板和订阅，并检查没有生成包。通过。|

**DEF-077** 源码复核发现两处授权缺口。追加修订的幂等重放会跳过依赖和覆盖许可检查，专业签核时新插入的高版本 ACL 也可能使闭包内较早读取的来源授权失效。现对重放复用原修订和依赖校验，端口返回后重新检查资产、来源、专业卡、发布清单、项目和有效期。撤权测试由第二个真实事务写入新策略，未虚报修复前曾有执行失败。

运行记录包括[离线与静态检查](20261230-211940-334/run.json)、[PG 命令与环境](20261230-211944-410/environment.txt)、[迁移输出](20261230-211944-410/upgrade.txt)、[合并输出](20261230-211944-410/pgtest.txt)和[原始及脱敏摘要](20261230-211944-410/digests.json)。执行时工作目录为 python，PYTHONPATH 指向该树 src，pytest 的 -o 赋值整体引用。Starlette TestClient 提示 httpx 弃用。文件路径与本地主机名已脱敏。正式顺序集成和台账状态以组合树复核为准，专业卡规则和跨资产共享策略分别留待 WP-053、WP-054，未据此批准真实企业方法。

2026-12-30 查阅 [CPython 3.14.5 graphlib](https://github.com/python/cpython/blob/v3.14.5/Lib/graphlib.py) 和[图遍历用例](https://github.com/python/cpython/blob/v3.14.5/Lib/test/test_graphlib.py)、[SQLAlchemy 发布记录](https://github.com/sqlalchemy/sqlalchemy/releases) 与 [PostgreSQL 方言测试](https://github.com/sqlalchemy/sqlalchemy/blob/rel_2_0_44/test/dialect/postgresql/test_compiler.py)。拓扑排序无法提供授权和固定修订校验，沿用现有有界依赖遍历、已锁定 SQLAlchemy 及 M01、M04 设施，未引入新依赖。原有选型见[目录说明](../../python/src/industrial_ai/industry/assets/README.md)。
