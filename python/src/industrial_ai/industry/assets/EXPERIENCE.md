# STEP-131 纠错案例与上游接口

迁移 0031 接续本分支 0030。experience_candidate 只保存受权的来源与脱敏引用、固定评价、独立签核及 I10 资产修订关系。experience_command 使用租户、项目、主体、操作和幂等键摘要去重。来源失效后，不再读取历史命令结果。

## 使用顺序

1. STEP-121 的 POST /api/v1/feedback 登记纠错。来源端必须校对 run_id、result_id、expected_revision、correction_ref 及原回答可见性。原文和未获批反馈不得直接进入共享知识或长期记忆。
2. POST /api/v1/experience-candidates 携带 feedback_id、asset_id 和 asset_revision。受信 source 端口检查反馈与脱敏版本、I10 适用范围、当前用途、消费者和 M18 权限。跨智能体要求共享授权。GET /api/v1/experience-candidates/{id} 返回最小状态和用于评价或签核的精确摘要。
3. POST /api/v1/experience-candidates/{id}/evaluations 携带 expected_revision 和 evaluation_id。M26 读取端必须返回对该摘要及全部消费者有效的证据。缺少真实授权、零样本、合成结果、失败和未执行安全回归均不得批准。
4. POST /api/v1/experience-candidates/{id}/decisions 携带 expected_revision 和 proof_id。签核端验证人工身份、签名与有效时间。批准与拒绝均要求当前主体独立于反馈者和提议者。批准时 adopt 端口在同一 PG 事务按目标版本 CAS 登记 I10 修订及回归请求，出现任何异常均回滚。拒绝不登记资产。后续 M04 审批、正式发布及消费方升级另行办理。

所有写操作使用 Idempotency-Key。组合根通过认证上下文构造 Experiences 和 Ports，事务端口负责复核实时凭据、项目授权、审计及错误脱敏。现有应用仅需装配 experience_router(factory)。新建独立合同入口可用 upstream_router(factory, tasks) 同时加载原 M09 的受保护事件与快照接口。上游通过 Authorization 头访问 /api/v1/runs/{run_id}/events，使用 Last-Event-ID 恢复订阅。遇 reset.required 后先读取同一运行的 snapshot。

## 验证范围

2026-12-30 查阅 [FastAPI 发布记录](https://github.com/fastapi/fastapi/releases)、[路由装配实现](https://github.com/fastapi/fastapi/blob/master/fastapi/routing.py) 与[嵌套路由用例](https://github.com/fastapi/fastapi/blob/master/tests/test_include_router_defaults_overrides.py)，沿用锁定的 FastAPI 0.168.4 和 Pydantic 2.14.4，复用既有 M09 流和 ProtectedRoute。未新增依赖。

离线 9 项覆盖授权、评价、审批、OpenAPI、SSE 元数据及拒绝伪审批字段。独立 PG 用例 test_wp066_experience.py 采用临时主体与合成端口。待集成受权的反馈、记忆、评价、审批、资产事务端和正式上游调用方。未取得 IN01、IN07 等真实输入授权，未执行真实企业联调、审批或发布。
