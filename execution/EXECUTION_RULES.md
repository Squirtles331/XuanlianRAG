# 执行调度、质量门禁与状态口径
execution/EXECUTION_GRAPH.json 是唯一执行图。order为优先级，前置E列表只指STEP工程完成，不是所有真实轨完成；JSON中的verification_gates为实际动作前置，门禁/输入均活检。当前包全部未开始。13阶段每阶段6包，每包两个步骤，实施/准备（记录实际代码或文档、commit、必要输入）及验证（真实执行、整改复测）。实施步骤通过工程审查后state=ENGINEERING_PASS；验证步骤全部 engineering_required Case PASS且提交证据才可ENGINEERING_PASS；所有本包真实轨通过才VERIFIED。前置可接受ENGINEERING_PASS或VERIFIED，不能接受IMPLEMENTED、BLOCKED、FAIL、NOT_STARTED；不因无E关系的真实阻塞停止其他安全事项。必须同时遵循安全底线：若已知缺陷影响其功能或授权，即使E满足也禁止运行相应路径。
State: NOT_STARTED/IN_PROGRESS/IMPLEMENTED/ENGINEERING_PASS/VERIFIED/BLOCKED/FAIL；验证允许工程通过而实际正式轨仍NOT_RUN/BLOCKED。在LEDGER逐Case记录NOT_RUN/PASS/FAIL/BLOCKED/NA；NA仅合法范围变更经批准，不允许将本包必要P0 Case标NA。挂起外部Case并不删除它。E required用例真实本地环境，例如容器、故障注入、安全，不用mock替代；MODEL或HUMAN真实输入缺失标BLOCKED。审计型工作包的离线Case表示规则/文档/流程演练，不是产品运行。所有PASS关联证据、当前commit/digest（S00用规格hash，审批用对应release）。 
## 门禁
G-S00-E 至 G-S12-E 逐阶段工程证据聚合，独立于真实完整验收。非依赖阶段不得为方便跳过工程必需测试；任一阶段未完整真实通过需如实标记。G-TECH只在1–75包所有必需用例（含真实模型、专业样本、容量、上游真实联调、staging）以及S00–S11工程门禁通过，S12技术制品/灾备证据真实齐备、无未关闭重大缺陷才可通过。WP075检查1–74的实际证据和门禁实现，不把G-TECH自身作先决条件。WP076实际试点签核只在G-TECH及IN11实际授权存在；可提前准备试点方案但不可实际动作。WP077实施真实试点前G-PILOT-AUTH及IN11完成；IN12为其产出，验证时要求实际记录、复测和负责人签核，不作为执行试点前置。WP078实际批准在G-PILOT-RESULT+IN13之后。G-PROD-AUTH不是已部署，仅独立生产许可；实际生产部署额外明确指令、审批窗口。G-S12-E记录本阶段工程/审查证据，不能反成为G-TECH前置。禁止循环、mock批准、自动签署。所有真实门禁须人工责任人实际签名凭证与scope/digest、期限。
## 每个验证步骤
- 读取Case JSON、各专项规格与用户业务数据。当通用Case指向多个测试检查点，逐条拆为断言/子fixture，不得仅一个检查点通过即PASS。源码对应的测试函数用Case ID标识或报告映射。正反例、限额、并发、失败路径、断流、旧版本、权限、schema及关键数值各按实际适用覆盖。
- 真实证据文件（非纯总结）记录cmd、退出码、stdout/stderr脱敏、commit/image digest/schema/manifest、数据版本、环境指纹、测试数量及失败、耗时、关联Case；业务专家另存正式批准引用。若修改相关版本/代码/策略/数据集导致证据失效，重新开启旧Case及依赖gate，不保持陈旧PASS。
- 每次新缺陷 DEFECTS.md登记ID、严重度、现象、复现、影响、根因、责任、改动、回归Case和当前证据；实测通过后关闭。高危安全/事实/数据/重复副作用/绕审不准豁免，其他风险接受需明示批准且不降低P0强制阈值。
- 运行静态validator核对图和LEDGER；S01新增项目真实门禁工具、实际命令、测试coverage映射、证据真实性检查（签核实际人）。静态工具只验证结构，不读取业务数据、不替代代码测试。工程状态、需求、Case和真实审批不能互相代签；实际证据细节归证据文件。
- 会话结束更新HANDOFF.md：当前HEAD、最新执行步、E已满足下一项、外部阻塞IN、影响范围和复测命令；在实际git记录改动，禁止凭聊天记录认定已完成。
