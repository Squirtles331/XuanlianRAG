# 数据模型、事务与派生一致性
PG单实例逻辑schema，非15套DB。主键UUID，UTC timestamptz，金额/指标Decimal numeric、币种与量纲字段、schema_version；JSONB仅可变结构且Schema验证，权限/状态/版本/键等用结构化列。所有租户对象tenant_id非空，关系必须同租户或独立公共授权关联；复合FK和unique index，查询前置scope；S00核对现有身份契约。系统公共资源明确owner scope，不用null自动当公共。RLS可作为防御层，若引入需验证连接池身份不串；应用授权不可省略。每个revision不可变，active binding CAS；表名以下为研发基线，具体字段长度/索引/约束迁移S01评审，不能自由拆出重复真源。
|schema/owner|权威实体及关键约束|
|---|---|
|governance M01|principal_ref、role_binding、resource_acl、delegation、egress_grant、audit_event、revocation_event；授权版本，范围+动作+对象版本，审计append-only|
|resources M02|quota_policy/revision、budget_reservation、usage_receipt、price_revision、usage_reconciliation；reservation/receipt唯一，锁定额度、币种|
|releases M04/M03|resource_revision、release_manifest、manifest_dependency、active_binding、provider_profile、model_profile、prompt_revision；digest和审批绑定|
|agents M05/M06|agent_definition、agent_revision、agent_release、agent_binding、agent_session；(tenant,agent_key)唯一，session属主及保留|
|workflows M07|workflow_definition、workflow_revision、workflow_release、node_type_revision、compiled_ir；semantic digest、layout分离、固定release|
|runtime M09|task、task_run、workflow_run_detail、agent_run_detail、step_run、step_attempt、execution_receipt、runtime_checkpoint、runtime_variable、task_event、human_action_request；run状态唯一、step(run,node occurrence)、attempt(step,attempt_no)、receipt(effect_key)、event(root,seq)、变量CAS|
|collaboration M10|collaboration_plan、plan_revision、assignment、blackboard_entry；assignment引用child run，不另复制权威状态，blackboard key+scope+version|
|knowledge M11–M15|knowledge_space、document、document_version、document_blob_ref、knowledge_binding、parse_revision、clean_revision、chunk_set、chunk、index_generation、embedding_space、projection_delivery、generation_binding；blob hash, source locator, child→parent同chunk set，active generation唯一|
|memory M18|memory_candidate、memory_record、memory_revision、memory_conflict、memory_scope_binding、memory_projection；scope+version、来源、有效期、墓碑|
|capabilities M19/M20|skill_revision、tool_revision、tool_invocation_ref；工具真实副作用receipt归runtime，禁止再造状态|
|industry M21|asset、asset_revision、asset_bundle、asset_dependency、strategy_binding；I01–I12类别和覆盖范围|
|facts M22|fact_candidate、fact_revision、fact_conflict、fact_evidence、fact_snapshot、snapshot_item；语义键、状态与证据绑定，唯一事实确认流程|
|materials M23–M25|material、material_revision、chapter_revision、candidate_patch、review_report、review_finding、review_decision、artifact、artifact_publication；base_revision+lock，审批digest+actor，文件hash|
|evaluation M26|dataset_revision、case_revision、eval_run、eval_case_result、metric_result、experiment、gate_evidence；数据集/策略/版本固定，分母及重复数|
|operations M09/M27|outbox_event、outbox_delivery、inbox_receipt、projection_tombstone、reconcile_cursor/report、incident；target+event去重，重试下次时间、租约与错误分类|
## 一致性
权威事务内写业务数据、版本、必要审计、outbox（event_id,aggregate_type,aggregate_id,tenant,aggregate_version,operation,payload_ref/hash,target,occurred_at, idempotency_key），每target独立delivery(status,next_retry,attempts,lease,fence,receipt)。投影幂等，target+event/aggregate+revision唯一；旧version或同version同hash no-op；同version异hash报告冲突，禁止盲覆盖。目标原子CAS或受控串行writer/lease，且读取使用前PG复核；无权限的外部投影禁止服务。删除先PG撤销+高版本墓碑，搜索/引用/下载即阻断；异步索引/缓存/对象清理需依赖核查与保留规则，已删除不得通过迟到事件复活。版本栅栏也约束对账修复。
对账：source和target分别稳定keyset分页，游标/高水位/批次数；逐项比对缺失、过期、hash差异、孤儿；不同排序/分页不能直接按页面差集判孤儿。target孤儿需权威二次查询和墓碑/延迟检查，repair事件有唯一键且再次版本校验；故障恢复从持久cursor继续，周期全量清扫覆盖超过两页及并发变更；高水位后的变化下一轮。记录分母、错误数、耗时及修复结果。备份恢复到隔离环境，恢复PG与对象、验证checksum，然后重放更新/撤销/删除及对账再放流量，不能因恢复旧数据突破当前授权。对象原始字节与PG元数据不原子：临时上传→验证hash→提交引用→定时清理无引用对象；已登记但字节缺失错误阻断。Qdrant/Redis派生可重建；恢复优先权威、安全、任务状态和正式成果。
