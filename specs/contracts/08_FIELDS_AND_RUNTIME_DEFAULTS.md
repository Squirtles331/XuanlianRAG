# 核心字段、状态约束、异常编码与配置基线
本文件约束实现最低字段及索引，不是已执行DDL。其余表按contracts/06扩展；S00确认字段与上游，S01及各所属包创建Alembic、真实约束/索引/锁/回滚测试及OpenAPI，生成可审查实际schema。不要提前在数据库中建立尚未实现的假业务表。
## 权威表必需列/约束
公共字段：id UUID PK，tenant_id UUID scope，created_at/updated_at timestamptz，created_by（可信principal引用），revision integer≥1，row_version（CAS）bigint，status枚举。不可变revision表仅增加新行，不更新正文和digest；变更激活指针另表。跨租户关联须显式公共授权，不允许以nullable tenant规避。
|表|最低字段（除公共字段）|约束/索引及并发|
|---|---|---|
|resource_acl|resource_type/resource_id, action, principal_type/id, scope_type/id, purpose, effect, auth_revision, expires_at|tenant+resource+principal查询，权威授权版本更新与撤权事件同事务|
|egress_grant|provider_revision, purpose, data_class, scope_id, approved_digest, max_limit, approved_by, expires_at|scope+provider+purpose；授予后活检；禁止明文secret|
|model_profile|provider_revision, capability, model_id, context_window, embedding_dim, distance, token_count_method, timeout_ms, price_revision, fallback_refs|capability枚举、embedding要求维数>0和space绑定；其他不得假造|
|budget_reservation|root_run_id, parent_reservation_id, logical_call_id, profile_revision, price_revision, currency, reserved_tokens, reserved_amount, actual_amount, state, expires_at|tenant+logical_call_id unique；root→scope锁序；numeric非负；unknown不可释放|
|usage_receipt|reservation_id, provider_request_id/internal_ordinal, tokens_in/out, fee, currency, certainty, occurred_at|tenant+reservation+unique receipt，重复settle幂等；amount nullable且certainty明确|
|agent_definition/revision|agent_key, owner, scope；revision_id, agent_id, schema_version, input/output_schema, profile_refs, digest|tenant+agent_key unique；tenant+agent_id+version unique|
|workflow_revision/compiled_ir|workflow_id, version, semantic_json, layout_json, schema_version, semantic_digest；compiled_ir, manifest_id, compiler_version, digest|语义不可变，布局不参与语义digest；发布时依赖解析完整|
|release_manifest/active_binding|resource_type/id, manifest_digest, dependency list, approval_ref；scope_type/id, target_key, active_release_id, rollout, generation|依赖非空合法，scope+target唯一；CAS原子切换|
|task/task_run|idempotency_key, payload_hash, owner, request_type；task_id, root_run_id, parent_run_id, run_kind, release_id, auth_ref, budget_ref, deadline, status, error_code, terminal_at|tenant+owner+action+key unique；root/status/updated索引；run status合法CAS|
|step_run/step_attempt|run_id, logical_node_id, occurrence, input_ref/digest, output_ref, step_status, effect_policy；step_id, attempt_no, lease_owner, lease_expires, fence, status, retry_at|run+node+occurrence unique；step+attempt_no unique；READY及expired lease索引|
|execution_receipt|effect_key, step_id, effect_slot, canonical_args_hash, intent_ref, response_ref, external_idempotency_key, effect_status, committed_at|tenant+effect_key unique；未知effect不可自动完成；验证fence|
|runtime_checkpoint/variable|run_id, seq/step_id, manifest_digest, state_ref；scope_node, variable_key, value_ref, value_schema, variable_revision|run+seq unique；run+namespace+key CAS|
|task_event|root_run_id, seq, event_type, version, run_id, parent/step/attempt ids, trace, sanitized_data, time|root+seq unique、root序列单调，索引cursor|
|human_action_request|run_id, subject_ref/version/digest, required_role, nonce_hash, expires_at, decision, actor, decided_at|nonce唯一/消耗一次；CAS PENDING→DECIDED/EXPIRED/CANCELLED|
|document_version|document_id, version, blob_ref/hash, media_type, classification, source_ref, parser/clean/quality refs, state|tenant+doc+version unique；原hash不跨租户泄漏|
|chunk|chunk_set_id, doc_version_id, chunk_id, parent_id, locator, content_hash, token_count, classification|set+chunk unique；parent FK同set；正文权限活检|
|index_generation|space_id, chunk_set_id/binding, embed_profile_revision, dims, expected_count, actual_count, verification_ref, publish_state|合法状态转换，binding单active；Qdrant payload scope/generation/chunk/version/hash|
|memory_revision|memory_id, scope_type/id, agent_scope, subject, key, value_ref, source_ref, valid_from/to, owner, decision_ref, hash|memory+revision unique，当前状态/撤销版本活检|
|fact_revision|fact_id, semantic_key, dictionary_revision, subject_ref, time_period, nature, value_decimal/text, unit, evidence_refs, conflict_id, confirm_ref|同语义键冲突检测；候选不进入确认查询，confirmed需要authority|
|fact_snapshot|source scope, item refs+revision, digest, invalidation_status|snapshot不可变，撤销仅改变可用状态，依赖索引定位下游|
|material_revision/chapter_revision|material_id, base_revision, template_revision, fact_snapshot, content_ref/hash, outline_ref；chapter_key, base_revision, editor, locked, content_hash|material+version、chapter+version unique，编辑CAS及锁|
|review_decision|material_revision, fact_snapshot, manifest_digest, findings_state, decision, reviewer, signed_at, expires_at|formal必须独立角色与精确digest，改变依赖需重新审查|
|artifact/publication|material_revision, format, draft/formal, file_ref, content_hash, size, review_decision_ref, published_at, revoked_at|formal publication独立授权，revoked活检|
|outbox_event/delivery|aggregate_type/id/version/hash, operation, event_id, target, payload_ref,time；event_id,target,status,attempt_count,next_retry,lease/fence,last_error|event+target unique；retry时间索引，回执唯一|
|projection_tombstone|aggregate_id, target, revoked_version, revoked_at, source_event_id|aggregate+target unique，版本单调；保留至少覆盖恢复/重放窗口（企业批准）|
## 状态/错误最小枚举
|分类代码|含义|调用者处理|
|---|---|---|
|AUTH_INVALID / ACL_DENIED / REVOKED|身份/权限/撤销|不得自动以系统身份重试，停止访问|
|EGRESS_DENIED / DATA_RESTRICTED|禁止外发|安全失败或本地确定性脱敏待批准|
|QUOTA_EXCEEDED / RATE_LIMIT / BUDGET_PENDING|额度/限流/收费未知|有限退避、批准回退或等待对账|
|PROVIDER_AUTH / PROVIDER_UNAVAILABLE / MODEL_SCHEMA_INVALID|外部API失败|认证错误不重试，临时失败按预算策略，输出不合schema明确失败|
|EMBED_SPACE_MISMATCH / INDEX_NOT_READY|向量/索引代际|禁混空间，必要时已批准词法降级或阻塞|
|DOC_UNSUPPORTED / DOC_CORRUPT / SCAN_REQUIRED / DOC_LIMIT|文档无能力或不安全|返回待处理，不空成功|
|NO_EVIDENCE / EVIDENCE_REVOKED / CITATION_INVALID|证据不足或引用失效|拒答/待核，正式阻断|
|FLOW_INVALID / NODE_DISABLED / VARIABLE_CONFLICT|图、节点及引用不合法|返回node/path错误，不执行|
|PLAN_LIMIT / DELEGATION_DENIED / DEADLINE_EXCEEDED|协同有界限制|停止/升级人工，保留部分合法成果|
|VERSION_CONFLICT / STALE_FENCE / EFFECT_UNKNOWN|并发/迟到/未知副作用|409、禁止旧提交、对账|
|HUMAN_EXPIRED / REVIEW_BLOCKED / APPROVAL_REQUIRED|待办过期或未满足审核|新审批/复检，不代签|
|DEPENDENCY_UNAVAILABLE / RECOVERY_REQUIRED|真实依赖故障|分类重试或fail-closed，告警|
## 配置基线（全部初始候选，真实环境批准后调整）
配置优先级：编译默认值→环境文件→安全配置/secret refs→批准release profile→更严格节点约束；低层不得放宽平台硬上限。deploy配置须显式必填、启动fail-closed；禁止默认生产provider secret或未授权网络出口。
|配置|候选/要求|
|---|---|
|environment / model_gateway|prod明确配置；真实模型全部需provider allowlist、secret_ref、数据审批；未配置禁用能力|
|task limits|max workflow nodes=100, edge=300, root parallel=4, depth=3, dynamic children=12, replans=2；所有负数/无限拒绝；按容量审批|
|timeouts|max node timeout=120s示例，长解析拆步骤；lease > 心跳且续约；外部调用timeout < deadline；visibility timeout与最长任务模式实测|
|retries|普通暂时故障最多3次候选，指数退避+抖动且受预算/截止；权限/非法输入/unknown effect不自动重试|
|upload|max file bytes、page count、archive ratio、解析CPU/内存及并发均企业确认；无配置采用安全保守边界并禁用未知类型|
|retrieval|dense/lexical top40、RRF k60、rerank40→10、最多3改写；按Agent profile和实际数据集调优|
|token|context_window来自模型profile；预留输出+工具schema+安全余量；hard ceiling不可覆盖|
|SSE|heartbeat候选15s，bounded buffer；租约/授权定期复核；保留和游标上限依批准政策|
|retention|raw document、memory、events、artifact、audit、backup和tombstones分类保留；禁止擅自永久保留或恢复删除|
|security|prod mandatory auth+ACL+egress+audit+budget；无授权故障关闭；测试mock仅非prod|
