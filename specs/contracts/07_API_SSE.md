# HTTP API / SSE / 内部契约
仅Python后端接口；上游Java身份、项目、业务API需要企业真实契约，不造实现。OpenAPI S01建立公共协议，以下资源组为基线；精确schema、示例、错误枚举于对应开发步写入openapi并契约测试。
- Base /api/v1，JSON UTF-8，UTC ISO8601，UUID和枚举，Decimal字符串。GET分页cursor+limit（上限配置）和授权过滤；POST异步任务202 {task_id,run_id,status_url,events_url}，短纯操作同步200/201；客户端不可上传可信身份字段。POST创建/执行/审批/发布需Idempotency-Key，修改草稿需If-Match或expected_revision。错误 RFC风格 problem {code,message,trace_id,retryable,details[]}，不暴露堆栈/secret/越权资源存在。400格式、401身份、403权限或404隐藏、409冲突/重复不同payload、422语义校验、429配额、503依赖暂不可用。
|资源组|主要路径和动作|契约重点|
|---|---|---|
|agents|GET/POST /agents; GET/PATCH /agents/{id}/revisions/{rev}; POST /agents/{id}/revisions、/validate、/debug、/releases、/rollback、/runs; GET /agents/{id}/releases|定义、编译、发布审批与运行分离，绑定AgentRelease|
|workflows|GET/POST /workflows; POST /workflows/{id}/revisions、/validate、/compile、/debug、/releases、/runs、/rollback; GET /node-types|草稿布局/IR、typed errors、禁任意代码|
|tasks/runs|GET /tasks、/runs/{id}、/runs/{id}/steps、/children、/events; POST /runs/{id}/pause、/resume、/cancel、/retry; GET /human-actions; POST /human-actions/{id}/decisions|真实状态、回执/版本、幂等、授权再验|
|knowledge|GET/POST /knowledge-spaces; POST /documents/uploads、/documents/{id}/versions、/process、/publish、/reindex、/revoke; GET /documents/{id}/quality、/chunks; DELETE /documents/{id}|隔离临时文件、异步入库、版本/代际、权限|
|qa|POST /sessions、/sessions/{id}/messages; GET /sessions/{id}/messages; POST /feedback|Agent release、证据、历史权限|
|memory|GET /memories、/memory-candidates; POST /memory-candidates/{id}/decisions; PATCH/DELETE /memories/{id}|候选/确认/冲突、版本、删除|
|skills/tools/assets|GET/POST /skills、/tools、/industrial-assets；POST /{group}/{id}/revisions、/validate、/releases；GET /asset-bundles|注册/风险/版本/审批、无任意执行|
|facts/diagnosis|GET /fact-candidates、/fact-conflicts; POST /fact-candidates/{id}/decisions; POST /fact-snapshots、/diagnoses/runs、/plans/runs|事实确认及依据|
|materials|GET/POST /materials; PATCH /materials/{id}/chapters/{chapter}; POST /materials/{id}/outline、/generate、/patches/{patch}/apply、/reviews; POST /reviews/{id}/decisions|CAS、草稿候选、正式人审|
|artifacts|POST /materials/{id}/artifacts; GET /artifacts/{id}、/download; POST /artifacts/{id}/publish、/revoke|草稿与正式、中央审核、鉴权|
|governance|GET/POST /model-profiles、/quota-policies、/egress-grants、/acl-bindings；GET /usage、/audit-events；POST /releases/{id}/approve、/activate、/suspend|角色校验、精确版本范围、密钥不回传|
|quality|GET/POST /datasets、/eval-runs、/experiments; GET /eval-runs/{id}/metrics、/release-gates; POST /incidents/{id}/actions|独立评测、证据不代签|
内部调用：CommandEnvelope(command_id, schema_version, principal_ref, trace_id, root_run, release, deadline, scope, payload_ref/hash)，Port返回TypedResult(output_ref, warnings, usage_refs, error_code, retryable)。合同测试覆盖非法字段、滚动兼容、scope和幂等；敏感内容以短授权引用传递。
SSE GET /runs/{id}/events 使用 Authorization 或可信同源会话（不得在URL暴露bearer），响应text/event-stream。不以stream本身触发任务执行，支持 Last-Event-ID，id=root:seq，event=run.state / step.state / child.linked / human.waiting / artifact.ready / usage.updated / error / token.delta / reset.required；data为已脱敏JSON，授权取消立即断流。心跳comment，断流不取消任务；客户端调用snapshot后继续订阅；每批校验主体与权限版本。分离正式关键序列与临时token流，客户端按最终结构化结果渲染。
