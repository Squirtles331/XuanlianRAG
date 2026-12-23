# Agent定义、工作流DSL和节点协议（P0冻结语义）
## 1. 智能体对象
AgentDefinition(agent_id, tenant_id, agent_key, owner, name, visibility, status); AgentRevision(revision_id, agent_id, version, input_schema, output_schema, role_key, type=configured|registered, execution_strategy, prompt_ref, model_profile_ref, retrieval_profile_ref, context_profile_ref, memory_policy_ref, skill_refs[], tool_refs[], knowledge_bindings[], industry_bundle_ref, workflow_ref?, eval_profile_ref, policy_ref, budget_ref, digest); AgentRelease(release_id, revision_id, manifest_id, state); AgentBinding(scope_type,scope_id,release_id,purpose,traffic_weight)只绑定不授权。AgentSession(session_id, tenant, workspace, user, agent_id, session_version, retention); AgentRunDetail(run_id, session_id?, release_id, input_ref, result_ref)不另设run状态。
统一 AgentInput(payload, attachments[], context_refs[], expected_schema, invocation_mode); AgentResult(status由M09投影, answer?, structured_output?, citations[], fact_candidates[], artifact_refs[], warnings[], confidence?非认证, usage_receipt_refs[], error?). 入口 create run→授权→pin release→分配子预算→任务调度→输出schema/证据检查。私有策略使用注册key与版本替换，不向底座注入任意函数； Agent能作为子任务、单独问答、Workflow节点调用。
## 2. 定义与编译
WorkflowDefinition(workflow_id, owner, scope, name); WorkflowRevision(id, workflow_id, semantic_version, input_schema, output_schema, variables[], nodes[], edges[], layout, limits, digest); WorkflowRelease(id, revision_id, manifest_id, compiled_ir_id). Graph: node(node_id, type_key, type_version, config, input_bindings, output_ports, error_policy, timeout_ms, retry_policy, budget_ref, position); edge(edge_id, source, source_port, target, target_port, condition?, order). layout存坐标/样式无语义；规范化稳定排序/hash。NodeTypeSpec: key/version/schema_version、config/input/output JSON Schema、port cardinality、executor_key/version、required_capabilities、effect(read|pure|candidate_write|approved_external_write)、idempotency_policy、timeout/retry ceilings、budget policy、debug policy、recovery policy、compatibility、tests。
DSL JSON的最小实例（仅协议示意，不是实现）：
```json
{
  "schema_version": "1.0",
  "workflow_key": "factory_qa",
  "input_schema": {"type":"object","required":["question"],"properties":{"question":{"type":"string"}}},
  "variables": [{"name":"question","source":"input.question","type":"string"}],
  "nodes": [
    {"node_id":"start","type_key":"start","type_version":"1","config":{}},
    {"node_id":"qa","type_key":"agent","type_version":"1","config":{"agent_release_ref":"approved-qa-release"},"input_bindings":{"question":{"ref":"input.question"}}},
    {"node_id":"end","type_key":"end","type_version":"1","input_bindings":{"result":{"ref":"nodes.qa.output.result"}}}
  ],
  "edges":[{"source":"start","target":"qa"},{"source":"qa","target":"end"}],
  "limits":{"max_nodes":20,"max_parallel":3,"max_depth":3}
}
```
示例省略服务生成ID、完整schema/预算等元数据；正式API使用完整Schema。发布时解析所有别名为固定release ID。输入变量只读；节点输出不可变且以node_id命名空间；可变变量仅assignment节点CAS且单写，跨分支必须显式merge。引用可指向授权输入、已确定在先的node输出、受控run vars；数组索引限定、缺失与null区分、默认值需符合schema。表达式为受限AST: const/ref/eq/ne/lt/le/gt/ge/and/or/not/is_null/exists/in，可选Decimal计算通过确定性transform/公式注册，限定长度深度、类型及集合规模，不支持函数调用/反射/任意脚本。若任一分支未执行，引用不得自动读其他变量；必须显式optional/default。
校验：schema、节点唯一、版本注册且兼容、入口/出口结构、端口多重性、入出边/可达、DAG环、跨Agent/子流引用递归、必需变量支配关系、条件穷尽或default、并发写冲突、join语义、能力权限/风险/外发/预算/深度/最大并发、正式产物不绕过中央门禁。返回 errors[{code,node_id,edge_id,port,path,message}]，无错误编译CompiledIR(规范节点拓扑、依赖、分支/合并规则、版本manifest、schema、digest、限制)。发布只接受同digest有效验证/审批、compare-and-swap；不可修改执行中IR。
## 3. 节点目录
|ID|类型key|输入→输出/设置|执行及失败语义|
|---|---|---|---|
|N01|start|业务input→映射变量|纯，唯一入口|
|N02|end|汇总变量→workflow result|纯，必需输出未达标失败|
|N03|agent|AgentInput+release→result|子run；同统一协议，默认等待子终态|
|N04|collaboration|目标+候选集合+预算→plan/result|受控Master规划，子run，按协同协议|
|N05|llm|批准prompt/model/slots→typed response|M03，外发+预算；输出无效有限修复|
|N06|retrieval|query/profile/kb bindings→EvidenceSet|M16，权限/代际二次校验|
|N07|parser|doc version→DocumentIR ref|M12，异步，解析失败明确|
|N08|fact_extract|evidence/dictionary→candidate refs|M22，不能确认事实|
|N09|metric|input facts/formula→computed candidate|确定性Decimal，缺数不可计算|
|N10|skill|skill revision+args→typed output|M19，依赖注册|
|N11|tool|tool revision+args→receipt/result|M20，批准风险，unknown effect停止|
|N12|condition|typed expression→branch key|必须default或穷尽，未选边SKIPPED|
|N13|parallel|input→独立分支|bounded fanout，独立变量|
|N14|merge|branch results→ordered result|ALL_REQUIRED_SUCCESS/ALL_TERMINAL/OPTIONAL_PARTIAL/FIRST_VALID(非关键)|
|N15|assignment|validated value→run variable revision|CAS，冲突显式失败|
|N16|transform|registered typed mapper→output|纯，无任意脚本|
|N17|human_confirm|subject version/action/approval→decision receipt|持久待办，不占worker，过期/拒绝显式处理|
|N18|review|material/fact/rule refs→findings|M24，不替人工签核|
|N19|artifact|document, format, mode→artifact ref|M25，draft/formal区分，正式中央门禁|
|N20|subworkflow|published child IR input→result|同任务引擎，限制深度/循环|
P1：N21 bounded_collection_loop（固定集合上限/迭代预算），N22 expert_consult（批准专家），N23 registered_api（白名单连接器），N24 reviewed_code（仅受审确定性注册代码，无自由上传执行），N25 scheduled_trigger，N26 event_trigger。P0已有系统定时对账/恢复，不等于用户事件触发。P0节点若专业后端未实现必须disabled；所有P0节点S10集成验收。
## 4. 执行语义
准备节点必须所有依赖边已确定且满足merge；condition非选分支传播SKIPPED，若join收到全SKIPPED则跳过，禁止伪成功。所有required成功才执行默认merge；ALL_TERMINAL显式输出失败/跳过状态，不隐藏；OPTIONAL_PARTIAL仅配置optional分支，关键审核/事实禁止partial；FIRST_VALID仅非关键可取消loser，记录已发生副作用不抹除。分支输出以分支ID排序，禁止后完成覆盖先完成。工作流失败可保留合法草稿，retry仅 从失败及依赖失效的下游重新执行，不能跳过证据更改导致的复审。
调试：validate仅静态；mock仅测试有水印；real_debug须外发授权/隔离预算命名空间，不改生产知识/记忆/正式成果、不执行外部写；可单步/指定节点以明确fixture输入运行，不能证明全图通过。发布：schema及编译→权限/安全→真实验证→审批→manifest→原子active pointer；历史版本可查看，回滚仅对新run指向合法release，旧run保留已固定内容及实时权限。禁止任意工作流在执行期间改图、节点代码/版本漂移。
