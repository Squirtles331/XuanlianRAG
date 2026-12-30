# 工业资产目录

## STEP-127 分期规划及材料交接

`Roadmap.sequence()` 校验分期、依赖闭包与环，在就绪项中按阶段、优先级和键排序。建设项绑定责任人、目标、差距、原始证据和风险，改善与费用只作为假设。提交前 `Planning.authorize` 必须重新检查同项目诊断、顾问和负责人确认、M22 事实快照与授权布局。

`Planning.plan(request)` 仅接受受审 I08 版本，材料类型和场景键使用 diagnosis、construction、transformation、application、presales。模板摘要为业务卡的规范 JSON 摘要。布局端必须返回与模板完全对应的章节键和事实键。建设与转型材料必须使用同一快照和已确认诊断的路线。没有批准的标准或模板时拒绝。

`Materials` 装配 M23 的 `Outline.model_validate`、`outline_draft`、固定快照取值端、受控对象存储和 `MaterialStore.create/current`。未知项由 M23 标注待补。put 和 matches 应绑定完整规划请求、命令号与后续修订链，防止同模板更换业务依据。提交审核调用 M24 `ReviewGate.record`，不得以受理、预览、规划确认代替签核。正式出件继续使用 M24 及成果端的中央门禁。

`interfaces.industrial_runs.industrial_run_router(factory)` 提供 POST /api/v1/analyses/runs、/diagnoses/runs 和 /plans/runs。工厂必须返回同一身份下的工作台和 M06 Submitter，固定用途和发布只能绑定一个场景。请求仅提交 CreateTask 和幂等键。注册、异步执行、存储、权限复核、模型及签核端口须待工程前置恢复后正式装配。

2026-12-30 对照 [CPython 3.14.5 graphlib](https://github.com/python/cpython/blob/v3.14.5/Lib/graphlib.py) 及[相应用例](https://github.com/python/cpython/blob/v3.14.5/Lib/test/test_graphlib.py)，复用标准库拓扑排序和当前锁定路由。十项离线用例涵盖五类模板、依赖与认证拒绝。测试客户端有既有 Starlette 兼容性弃用提醒，本分支未改依赖。未执行真实专业验收或交付。

## STEP-125 受审问卷与评分候选

`Diagnosis.candidate(scope)` 只在目录复核已批准的 I07 和受信 M09、M22 适配器核实企业、工厂、车间、基准期、问卷、方法与快照后运行。场景键为 diagnosis。回答和问题清单绑定证据，缺失、证据不足、冲突均停止汇总。实际计分和等级下限只从授权方法加载。均值保留分子和分母，不做未授权的精度处理。调用 `confirmed(scope,expected,decision)` 必须复算全部结果并消费真实人工确认记录，只接受可信读取端返回的确认人。

2026-12-30 查阅 [CPython 3.14.5 decimal](https://github.com/python/cpython/blob/v3.14.5/Lib/decimal.py) 和[对应测试](https://github.com/python/cpython/blob/v3.14.5/Lib/test/test_decimal.py)，复用标准库十进制和现有 I07 合同。五个离线算例通过，均为合成口径。专家依据、业务案例与人工审批未验证。

## STEP-107 显式升级与兼容节点

迁移 0027 接在 0024 后，新增按项目和智能体保留历史的 strategy_binding。组合根用 `StrategyService(catalog, review, regression)` 绑定 M05 固定发布复核、M26 独立回归凭证。先 `analyze(Subscription)` 获取影响摘要和变更清单，按摘要取得受信回归证据，再 `subscribe(OptIn, key)`。只影响选中订阅者。回退同样重新审批并追加版本。运行时用 `resolve(conn,agent,revision)` 实时复核，M09 仍管理运行。没有受审服务时禁止装配。离线用例覆盖层级隔离和执行器撤权，PG 用例另行执行。

2026-12-30 查阅 [pluggy 1.6.0 注册机制](https://github.com/pytest-dev/pluggy/blob/1.6.0/src/pluggy/_manager.py)。只需两个固定受审处理器，无需动态插件发现，沿用 M07 的 Registration。由 `node_registrations(Registration, approved, skill, tool)` 注册 N10 与 N11。处理器分别是获准调用 M19 与 M20 的 M09 适配器，必须核对固定标识、预算、角色、实时权限与副作用键，审批缺失时节点不启用。

## STEP-105 专业卡与签核

专业卡用 `cards.py` 的 I01–I12 封闭合同，按 `digest(card.model_dump(mode="json"))` 保存到受控对象存储。草稿通过 STEP-103 登记固定的原件、专业卡摘要和依赖。禁止填写企业演示数据代替批准的真实方法。`AssetPorts.review` 绑定 `reviewer(read, authority)`。内容读取端必须校验原件和卡片身份，授权端须从真实签核记录验签并核对职责、所有引用、授权、脱敏和签核独立性。签核绑定整个修订摘要，过期和撤销立即失效。`load_card(conn,catalog,revision_id,read)` 读取可用的强类型业务对象，调用者仍须单独确认当前行业及场景适用。
 
2026-12-30 查阅并复用已锁定的 [Pydantic 2.14.4 TypeAdapter](https://github.com/pydantic/pydantic/blob/v2.14.4/pydantic/type_adapter.py#L325) 和[兼容声明](https://github.com/pydantic/pydantic/blob/v2.14.4/pyproject.toml)，MIT，Python >=3.10。共享资产包沿用现有审核端口及 PostgreSQL 保持版本。离线用例覆盖术语、问卷、缺失值和撤销，未调用外部模型，正式审核和专业数据须另获授权。

## STEP-103 目录和显式订阅

`AssetCatalog(engine, access, AssetPorts(...))` 在每次操作绑定 M01 身份和同一主体的 M04 发布读取端。受信 `scope` 必须核对主体、租户、项目及真实行业、企业、工厂或智能体归属。公共层取当前租户编号，项目层取当前项目编号。跨项目只允许有明确授权的企业、行业和公共定义。私有和项目资源不可通过上层目录隐式共享。

`allow_override` 必须复核来源关系，并对两个不可变版本的实际内容逐字段判定。禁止覆盖强制安全规则。未提供经批准的白名单时必须拒绝覆盖。`review` 必须核对原件、专业内容、依赖许可、审批和数据分级。技能、工具和评测集仅登记受权的实体版本。没有正式专业输入时不得批准使用。

由 `interfaces.assets.asset_router(factory)` 显式注册 HTTP 入口。所有带请求体的 POST 必须含幂等键，独立创建不发放 ACL。

1. `POST /api/v1/industrial-assets` 注册类型、名称键、作用域和归属，`GET` 按可见定义编号分页。
2. `POST /api/v1/industrial-assets/{id}/revisions` 使用行版本追加来源、专业卡指针和摘要、有效期、依赖及可选的明确覆盖关系。
3. `POST /api/v1/industrial-assets/{id}/validate?revision_id=...` 生成 M04 模板。经独立审批及发布后以 `POST /api/v1/industrial-assets/{id}/releases` 登记具有相同内容的固定发布。
4. `POST /api/v1/asset-bundles/validate` 按显式修订列表生成包清单。已批准版本通过 `POST /api/v1/asset-bundles` 固定登记。包按项目授权，`GET` 按可见编号分页。使用包需逐项复核原版和所有传递依赖。
5. 在外层已授权业务事务调用 `resolve(conn, revision_id)` 或 `bundle(conn, bundle_id)`，每次重新核对，不传递授权。禁止覆盖旧草稿或从名称自动选择最新版本。

2026-12-30 查阅已锁定的 [Pydantic v2.14.4 发布记录](https://github.com/pydantic/pydantic/releases/tag/v2.14.4)、[TypeAdapter 实现](https://github.com/pydantic/pydantic/blob/v2.12.5/pydantic/type_adapter.py#L359)和[判别联合用例](https://github.com/pydantic/pydantic/blob/v2.12.5/tests/test_discriminated_union.py)。沿用项目现有 MIT 许可的 Pydantic 和 SQLAlchemy，将准入逻辑固定到受审合同。名称匹配不能决定作用域和覆盖关系，未为模糊匹配新增依赖。

依赖本分支迁移 0024。离线结构与专用 PostgreSQL 发版用例位于两个 `test_wp052_assets.py`。正式集成待 STEP-098、100、074、036 通过，真实企业批准另验。
