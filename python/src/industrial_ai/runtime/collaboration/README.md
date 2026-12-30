# M10 有界协同

STEP-071 的 select 只从当前授权的已发布清单确定入口，自动模式要求唯一优先级首选。isolate 消费 M05 固定策略、M02 子账和 M09 父子租约的受信投影，重新核验范围并隔离缓存、私有策略和记忆。禁止调试读取生产记忆。业务调用者不得自行提供策略摘要或投影。离线与 PG 用例见 test_wp036_isolation。M05、M09、M02、M08 和安全评测尚待正式接线。

STEP-069 提供 N04 的 CollaborationNode.advance。外层 M09 端口 pin 解析实际发布、IR 与调试空间，observe 重验结果授权。按波次派发并让出等待，调试禁止工具并分离额度。只有 complete 分支能映射 result，尚未挂接工作流目录或执行真实模型。离线与 PG 用例见 test_wp035_node。

STEP-067 由 M09 在受控检查点调用 Replanner 追加修订。受信端口复查未决副作用、预算余额和决定，返回已终结项。原始限额和完整波次前缀被冻结，最多两次重规划。重算新建逻辑项，改变既有输入的请求拒绝。recovery 只建议处置策略。离线与 PG 用例见 test_wp034_replan。

STEP-065 的 Blackboard 每次读写调用 verify 确认 M09 实际成员、授权结构、证据和内容引用。写入冲突返回 Publication.conflict，需正常提交后独立处置，读路径不采用候选。aggregate 仅汇总经 M09 校验的投影并保留冲突证据，材料发布仍走中央审核。用例见 test_wp033_board 与 test_wp033_collaboration。

STEP-063 在同一 PostgreSQL 事务内按计划锁、实时复核、额度预留、M09 子运行创建、委派登记的顺序处理。live 端口必须核对上游、父租约、取消和实际绑定，两个写端口拒绝事务外发。部署前还需 M02/M09 正式接线。离线授权边界见 test_wp032_delegate。

STEP-061 基于 M07 编译合同的独立实现。由受信装配器根据当前父运行、节点发生号、智能体祖先、已发布白名单、预算和委派权限生成 Authority。规划端只提供 CollaborationPlan 受限业务引用。compile_plan 将依赖转换成不超过四路并发的独立 N01/N03/N13/N14/N02 图，交给同一 M07 Compiler 编译。N03 的 task 端口是由受信调用方按 i 加 item_id 的十六进制键提供的字符串引用，实际受权结果统一经 M09 交付。Plans.create 在父租约事务登记同一节点的唯一首版计划，check 端口必须核准 M07 真实编译结果、决定、作用域、限额及当前工作权。

2026-12-30 核对 [CPython 3.14 拓扑工具](https://github.com/python/cpython/blob/v3.14.0/Lib/graphlib.py)和[循环检测用例](https://github.com/python/cpython/blob/v3.14.0/Lib/test/test_graphlib.py)。采用标准库 graphlib（PSF 许可）处理有限任务依赖，复用仓库的 M07 编译、Pydantic 和 SQLAlchemy。无新增运行引擎或模型调用。离线覆盖见 test_wp031_plans，专业节点、父租约与真实发布装配仍需恢复工程前置。
