# STEP-007/STEP-008 执行证据（WP-004 协议冻结）

## 证据生成时间
- 2026-12-23，d:\project\智能工厂智能问答知识库（Git b8c5723 基线之上）

## STEP-007 实施：协议契约审查（TC-004-POS）

### 审查范围（6 份契约全文逐段读取）
| 契约 | 核心内容 | 结论 |
|---|---|---|
| 03_AGENT_WORKFLOW.md | AgentDefinition/Revision/Release/Binding/Session、AgentInput/Result、WorkflowRevision、DSL 受限表达式（const/ref/比较/逻辑/is_null/exists/in，无函数调用/反射）、节点目录 N01~N20（P1: N21~N26）、执行语义（SKIPPED 传播、merge 四模式、retry 仅从失败及失效下游）、发布（digest CAS、不可修改执行中 IR） | 语义自洽 |
| 04_RUNTIME_COLLABORATION.md | Run/Step/Attempt 三级状态机、幂等创建（idempotency_key+payload hash，异 payload 409）、fencing token、effect_key 不含 attempt_no、checkpoint/恢复、HumanActionRequest（nonce+expected_revision CAS）、协同四入口、Plan/Assignment/Blackboard（CAS 写入、逐次授权）、限额 max_depth=3/max_children=12/max_replans=2/max_parallel=4、PG root run 单调 seq 事件 | 语义自洽 |
| 05_MODEL_SECURITY_RELEASE.md | ProviderProfile/ModelProfile、路由优先级、fallback 边界（Embedding 同空间）、429/5xx/401/400 处理、预占预算 worst_case、D1~D4 数据分级、不可信内容隔离、draft→validated→approved→published→suspended/revoked、ReleaseManifest 联合发布 | 语义自洽 |
| 06_DATA_CONSISTENCY.md | PG 单实例逻辑 schema（15 schema 分区）、公共字段/revision 不可变/active binding CAS、14 域权威实体表、outbox/inbox/tombstone 投影幂等、对账稳定 keyset 分页、对象字节临时上传→验 hash→提交引用 | 语义自洽 |
| 07_API_SSE.md | /api/v1、202 异步任务、Idempotency-Key/If-Match、RFC problem 错误、资源组 13 类、CommandEnvelope/TypedResult、SSE Last-Event-ID/heartbeat/脱敏/授权取消断流 | 语义自洽 |
| 08_FIELDS_AND_RUNTIME_DEFAULTS.md | 权威表必需列/索引/并发约束、状态/错误最小枚举（AUTH_INVALID~RECOVERY_REQUIRED）、配置基线（候选阈值，未批准不得放宽/冒充实测） | 语义自洽 |

### 与模块规格交叉核对
- M09 唯一运行权威（run 状态唯一）与 04 状态机、06 runtime 表一致；
- M07 编译/M08 决策/M10 协同计划不写运行状态与 06 collaboration"不另复制权威状态"一致；
- effect 回执归 runtime（execution_receipt），M19/M20 工具真实副作用禁止再造状态；
- N11 tool "unknown effect 停止"与 04 WAITING_RECONCILIATION 及 08 EFFECT_UNKNOWN 处理口径一致。

### 反例检查口径确认（TC-004-NEG）
契约中已明确禁止的路径（终态复活、伪成功、partial 关键节点、CAS 冲突静默、
effect 同键异参、递归超限、未知副作用自动重试）全部可在决策表中编码并被拒。

## STEP-008 验证：状态及依赖决策表反例检查

### 交付物
`tools/verify_s00_protocol_matrix.py`：将 03/04/08 契约语义编码为可执行决策表
（Run 12 态 / Step 12 态 / Attempt 7 态转移表、协同硬上限、merge 四模式枚举、
effect_key 幂等语义），共 16 项检查（正例 6 + 反例 10）。

### 真实执行
```
命令: python -X utf8 tools\verify_s00_protocol_matrix.py
退出码: 0
输出: PASS run_happy_path / run_pause_resume / unknown_reconciliation /
      attempt_lifecycle / merge_all_required_success / effect_key_dedup /
      terminal_revival / unknown_auto_retry / depth_limit /
      children_replan_limits / merge_pseudo_success / critical_partial /
      merge_mode_unknown / cas_conflict / effect_args_changed / first_valid_critical
      结果: 通过 16/16 (正例6 反例10)
```

### 覆盖的反例维度（对照 STEP-008 规定动作）
- 递归：max_depth=3、children=12、replans=2 硬上限拒绝
- skip：未选边 SKIPPED 传播、全 SKIPPED join 不伪成功
- merge：ALL_REQUIRED_SUCCESS 分支失败/跳过不成功；关键节点禁 partial；
  FIRST_VALID 仅非关键；未知 merge 模式拒绝
- CAS：变量 revision 冲突显式 VARIABLE_CONFLICT；effect_key 同键异参拒绝复用回执
- 未知副作用：UNKNOWN→WAITING_RECONCILIATION，禁自动重试/伪成功
- 终态不复活：SUCCEEDED/FAILED/SKIPPED 无出边

### 判定
- TC-004-POS：统一权威及禁止规则无冲突（审查+决策表正例）→ PASS
- TC-004-NEG：反例全部被决策表拒绝，异常路径产生明确拒绝而非假成功 → PASS
- 审计轨演练性质已声明，不替代 S03+ 运行时真实轨
