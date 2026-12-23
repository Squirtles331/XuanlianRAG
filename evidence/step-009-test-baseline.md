# STEP-009/STEP-010 执行证据（WP-005 测试基线）

## 证据生成时间
- 2026-12-23，d:\project\智能工厂智能问答知识库（Git b8c5723 基线之上）

## STEP-009 实施：测试轨、候选阈值、用例数据治理确认

### 测试轨确认（11 轨，specs/10_TEST_EVALUATION.md 与 TEST_CASES.json 实际值一致）
实际分布（368 用例）：OFFLINE=136、E2E=49、SECURITY=41、CONTRACT=47、
INTEGRATION=24、AUDIT=22、RECOVERY=15、HUMAN=13、MODEL=18、APPROVAL=2、
PERFORMANCE=1。轨枚举封闭性经脚本核验通过。

### 候选阈值登记（来源 08_FIELDS_AND_RUNTIME_DEFAULTS 配置基线，全部 BLOCKED）
max_workflow_nodes=100、max_edges=300、root_parallel=4、depth=3、
dynamic_children=12、replans=2、retries_transient_max=3、retrieval dense top40/
RRF k60/rerank 40→10/最多3改写、sse_heartbeat=15s、max_node_timeout=120s。
**依据 08"全部初始候选，真实环境批准后调整"及 TC-005 验收"真实阈值未确认标
阻塞"：上述阈值在 IN08/IN09/企业批准前不得作为任何实测通过标准，仅作工程
实现默认值候选。**

### 真实模型重复运行与客户划分
- 真实模型轨（MODEL=18 用例）全部依赖 IN02（未提供）→ BLOCKED；
  重复运行协议按 05"记录观测版本和时间、回归漂移、不承诺完全复现"冻结口径。
- 客户划分按 IN03/IN08（留出集与专家 rubric）未提供 → BLOCKED；
  治理规则冻结口径：数据集/策略/版本固定、分母及重复数可审计（06 evaluation 域）。

## STEP-010 验证：映射、零分母与样本污染核验

### 交付物
`tools/verify_s00_test_baseline.py`：对冻结 JSON 做真实交叉核验。

### 真实执行
```
命令: python -X utf8 tools\verify_s00_test_baseline.py
退出码: 0
结果: 通过 6/6
  PASS P0需求正反用例全覆盖（150项需求×实施包全部存在POS+NEG覆盖）
  PASS 工作包零分母（78包均有用例）
  PASS 门禁零分母（17门禁均有必需用例）
  PASS 门禁用例引用有效（17门禁全部可解析）
  PASS 输入状态一致性（IN01~IN13 全部 NOT_PROVIDED，无捏造输入）
  PASS 轨枚举封闭（368用例轨值全部合法）
```

### 真实输入依赖映射（脚本实测输出）
| 输入 | 阻塞用例数 | 涉及轨 |
|---|---|---|
| IN01 身份契约 | 2 | E2E |
| IN02 模型授权 | 18 | MODEL |
| IN03 真实资料 | 12 | HUMAN,MODEL |
| IN04 诊断方法 | 2 | HUMAN |
| IN05 指标口径 | 6 | HUMAN,MODEL |
| IN06 材料模板 | 5 | HUMAN,MODEL |
| IN07 上游接口 | 2 | E2E |
| IN08 评测数据 | 6 | HUMAN,MODEL |
| IN09 容量限额 | 2 | PERFORMANCE,RECOVERY |
| IN10 部署拓扑 | 3 | INTEGRATION,RECOVERY |
| IN11 试点批准 | 2 | APPROVAL,HUMAN |
| IN12 试点结果 | 2 | APPROVAL,HUMAN |
| IN13 生产审批 | 1 | APPROVAL |

### 零分母与样本污染结论
- 全部工作包/门禁分母非空、可统计；
- 样本污染控制：S00 阶段无任何评测数据入库（IN03/IN08 未提供），fixture 与
  真实材料边界已登记（step-005-enterprise-inputs.md）；不存在留出集污染风险。

### 判定
- TC-005-POS：全部 P0 要求有正反用例 + 真实阈值未确认标阻塞 → PASS
- TC-005-NEG：缺失输入映射到明确 BLOCKED 轨与阻塞用例数，无假成功 → PASS
