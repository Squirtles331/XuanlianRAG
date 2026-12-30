# M22 事实候选与版本

STEP-109 位于隔离开发分支。依赖 STEP-106、092、032 通过后再集成。工作进程只从 M17 本轮登记证据中通过 `FactCandidate.extract` 解析模型的 `Claim` 和证据号，调用 `FactService.propose`。语义键由主体及类型、属性、业务范围、起止日组成。同一字典、来源原版及定位的重复值按内容摘要去重。冲突保留到人工明确决定，估计和未知值保留性质。

请求级工厂 `fact_router(factory)` 从令牌及追踪号装配 `FactService(engine, access, dictionary, evidence, approve)`。三个受信端口均使用传入事务、禁止外发。字典端检查已批准 I02 精确版本、字段和用途，证据端从受权登记取回完整原版切片并核实主体、边界、数据分级和内容许可，决定端核对实际人审主体、权限、当前决定号和精确载荷，包括全部竞争编号。候选不能自行上传确认信息。

- `GET /api/v1/fact-candidates`、`GET /api/v1/fact-conflicts` 支持 limit 1 至 50 和排他 cursor，取上页最后候选编号。
- `POST /api/v1/fact-candidates/{candidate_id}/decisions` 需要 Idempotency-Key、action（confirm、reject、revoke）、expected_generation、decision_id 和明确的冲突集合 resolve。冲突确认时选中值成为当前版，保留历史与决策记录。
- `current(conn, fact_id, expected)` 必须使用消费业务的同一事务，每次重新验证活动版本、冲突及证据资格。

2026-12-30 参考 [LangExtract 1.7.3 发布](https://github.com/google/langextract/releases/tag/v1.7.3)、[字段和字符定位](https://github.com/google/langextract/blob/main/langextract/core/data.py#L60)及[包声明](https://github.com/google/langextract/blob/main/pyproject.toml)。该包声明 Apache-2.0、Python >=3.10。项目要求既有 M03 受控调用、M17 证据身份及人工决定，不增加第二条模型调用链。复用已锁定的 Pydantic、SQLAlchemy 和标准库 Decimal。单元测试 `tests/unit/test_wp055_facts.py` 首次 3 项通过。真实 PG 结果由主智能体统一登记，企业字典、真实模型和业务验收待授权。
