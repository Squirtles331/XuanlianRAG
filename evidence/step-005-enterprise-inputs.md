# STEP-005/STEP-006 执行证据（WP-003 业务输入登记）

## 证据生成时间与环境
- 2026-12-23，d:\project\智能工厂智能问答知识库（V3.0 启动包）

## STEP-005 实施：企业输入收集与登记

### 输入清单核对（命令: python -X utf8 -c 读取 execution/LEDGER.json inputs）
```
IN01~IN13 全部 state=NOT_PROVIDED, evidence=[] —— 与 execution/ENTERPRISE_INPUTS.md 登记表一致
deploy.state=NOT_AUTHORIZED
```
13 项输入的责任方与用途对照（ENTERPRISE_INPUTS.md 逐项核对完成）：
- IN01 身份契约（Java issuer/audience/claims/credential/RBAC）— 用于身份真实联调、ACL
- IN02 批准的 LLM/Embedding/Rerank 外部 API 与预算/secret 途径 — 用于 MODEL 轨与外发验证
- IN03 真实资料/客户授权与数据分级 — 用于真实解析/检索/事实评测
- IN04 智能工厂诊断方法/评分口径及审核人 — 用于真实诊断
- IN05 事实字典/真实指标公式 — 用于真实事实/规划
- IN06 5 类正式材料模板与独立签核流程 — 用于写作/审核/正式成果
- IN07 真实 MES/ERP 只读 API 或不接入批准 — 用于真实接口联调
- IN08 正式评测数据/rubric/批准指标 — 用于 MODEL/HUMAN 质量轨
- IN09 容量/配额/SLO/RPO/RTO — 用于性能灾备
- IN10 生产部署拓扑/密钥设施/告警值班 — 用于 staging/生产准备
- IN11 实际 Pilot 批准 — 用于实际试点
- IN12 实际 Pilot 结果与人审签核 — 用于生产审批前提
- IN13 独立 Production 审批与部署授权 — 用于生产放行

### 授权调用核查（TC-003-POS 必查项）
本会话执行的全部命令均为本地静态校验、依赖安装（PyPI 公共源）、许可证元数据读取
与 pip-audit 公共漏洞库查询；**未调用任何外部模型 API、未使用任何真实客户数据、
未执行任何付费/外发操作**。IN02 等授权输入保持 NOT_PROVIDED，无授权调用=0。

## STEP-006 验证：逐项状态与阻塞轨映射（TC-003-NEG 口径）

### 真实验收缺口（明确登记，不掩盖）
| 输入 | 缺失后果（被阻塞的真实轨） | 阻塞类型 |
|---|---|---|
| IN02 | 所有 MODEL 轨用例（真实 LLM/Embedding/Rerank 协议与准确率验证） | BLOCKED 待授权 |
| IN03 | 真实资料解析/检索评测用例 | BLOCKED 待授权 |
| IN04/IN05/IN06 | 真实诊断/事实/正式材料验收用例 | BLOCKED 待专家提供 |
| IN07 | MES/ERP 真实接口联调用例 | BLOCKED 待接口契约 |
| IN08 | MODEL/HUMAN 质量轨（评测集与 rubric） | BLOCKED 待批准 |
| IN09 | PERFORMANCE 轨（容量/压力环境） | BLOCKED 待规格 |
| IN10 | staging/生产准备工程 | BLOCKED 待运维输入 |
| IN11/IN12/IN13 | 试点/生产门禁（APPROVAL 轨） | BLOCKED 待审批 |

上述 BLOCKED 仅阻塞对应真实轨 Case；按 EXECUTION_RULES 不冻结无依赖安全工程
（S01 起的工程轨、OFFLINE/CONTRACT 轨继续推进）。

### 虚构 fixture 与真实材料的区分（TC-003-NEG 必查项）
- 已使用的 fixture：`tools/verify_s00_environment.py` 内生成的样例 PDF/DOCX/XLSX/PNG
  （明确标注为代码生成的冒烟样例，非企业真实材料）
- 真实材料：0（无任何企业真实数据进入工作区或证据）
- 结论：fixture 与真实材料边界清晰，无以虚构样本冒充正式验收证据的情况

### 状态判定
- TC-003-POS：无授权调用/数据均未执行 + 真实验收缺口明确 → PASS
- TC-003-NEG：缺失输入均映射到明确 BLOCKED 轨，无假成功 → PASS
- STEP-005 → ENGINEERING_PASS；STEP-006 → ENGINEERING_PASS
- 本包 VERIFIED 与否不受影响：WP-003 全部用例（TC-003-POS/NEG，AUDIT 轨工程必需）已通过
