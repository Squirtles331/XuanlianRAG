# STEP-121 智能工厂工作台

组合根向 `interfaces.workbench.workbench_router(factory)` 注入每次请求独立的 `Workbench`。在 M05 先登记企业提供的首批智能体与固定发布，将经批准的 `Entry` 序列注册到工作台。每个入口固定场景、智能体、用途、发布及修订摘要。未获得正式输入时不预置企业配置或身份。

- `GET /api/v1/workbench` 调用 M05 的 `resolve_for_task` 和上游授权列表，按当前项目展示入口、会话、资料、任务、成果、待办和异常。受信 `recent` 与 `inspect` 需在同一主体下逐项复查。
- `POST /api/v1/sessions/{session_id}/summaries` 仅接受提要场景发布，调用 M06 `submit_question`，问答、核验、历史、改问和事件订阅沿用既有 sessions、runs 资源。
- `POST /api/v1/feedback` 在授权事务中写入迁移 0036 建立的 qa_feedback。必须装配 `target` 核实本人已提交回答、资料与纠错引用的授权及版本。反馈只作后续评测输入，不能自动成为知识、事实或记忆。
- `transaction` 必须按请求提供短事务、项目级授权、提交前身份复核与审计，例如复用当前受信目录事务。装配缺失时不启用入口。

2026-12-30 对照 [FastAPI 0.135.1 路由](https://github.com/fastapi/fastapi/blob/0.135.1/fastapi/routing.py) 和既有 ProtectedRoute，沿用锁定 FastAPI 0.168.4 和 M06/M09，不新增依赖。离线校验覆盖入口和路由合同。PG 另行验证，真实角色接入、专业发布、模型和知识数据需正式授权。
