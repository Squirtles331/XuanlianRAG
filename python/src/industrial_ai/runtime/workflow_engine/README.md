# M08 工作流执行

## STEP-129

delivery.template 使用获批资源编号和独立预算构造工作流修订。固定图按并行专业分析、显式汇合、写作、审核、确认、交付排序，混合图在写作前增加 M10 协同。用户目标是唯一的业务输入，专业分析和写作的端口需由部署清单确认。生成结果通过 M07 编译、M04 审批和 M09 受权调度。正式出件还须在同一事务经 M24 签核复核和 M25 登记，不能从图上的确认标记推断签核。

readiness 逐项核对 N01 至 N20 目录及受信部署探测结果，未接通时 prepare_delivery 拒绝申请正式编排。WorkflowDriver 只提交业务派发建议，M09 投递前和各专业服务执行前仍须重新授权。未配置真实协同、审批及专业服务，未启用任何新执行器。WP-065 离线用例覆盖两种编排、缺失能力、中央门禁拒绝和错误交付回执，不代表真实 20 节点验收。

2026-12-30 延用 M08 的既有图调研与锁定的 Pydantic 2.14.4，另核对 [校验源码](https://github.com/pydantic/pydantic/blob/main/pydantic/functional_validators.py)和[实例重校验用例](https://github.com/pydantic/pydantic/blob/main/tests/test_model_validator.py)。流程身份、签核与版本约束由现有项目合同处理，不新增流程框架。

## STEP-059

沿用本模块已调研的图执行方案。WorkflowDriver.advance 只推进一个原子批次，wake 只读取一次已登记的关联。权威端负责检查点、待办、租约、预算、权限复核及回执。需要向驱动器提供 M09 快照、固定工作流的 M07 解析、M09 事务提交及可选的受权意图预留端口。调度命令按运行和检查点版本去重，提交时必须校对提议及当前权限，原子保存分支、变量、输出和待派发意图。未装配的能力继续关闭。

离线测试覆盖每步重建驱动、同版本重放、串并行和条件跳过、人工确认及子流程唤醒、错误关联、旧版本和迟到回执。累计 43 项通过。尚未做真实任务队列、跨进程故障演练或外部业务验证。

## STEP-055

`calls.prepare` 绑定 N03、N05、N17、N20 的固定资源、授权输入和 M09 工作权，复用 M09 的 Effect 及逻辑去重键。组合根必须提供当前租户、项目、主体、固定发布、委派交集、租约和额度核验端口。子任务身份用稳定资源编号检查祖先递归，不能靠切换发布重入。

`follow` 每次只调用一次权威端口。首次由 M09 按工作权和效果键登记意图，后续唤醒必须传入持久化关联编号并读取原始关联。调用者在父检查点持久化子任务或人工待办并交还工作权。没有外部模型、子流程或人工服务时继续禁用对应节点。未经确认的费用、未知效果、失败、部分成功、撤权和审批拒绝分别停止或进入对账。入口出口通过 STEP-053 的 project 投影，校验结构由调用方注入 M06 校验器。

仍待装配 M09 实际工作流子运行和事件、M03 计费调用与人工授权适配器。离线用例以受控合同输入演练，不宣称已经执行真实收费动作或签核。

## STEP-053

调用 `NodeCatalog(control_nodes())` 注册本地条件、并行、合并及赋值节点。变换器由部署端提供固定 mapper_ref 与已审核的纯映射端口。`decide(ir, snapshot, check=validate_payload)` 根据 M09 当前版本、输出引用和变量快照产生建议。受信调用者负责在读取快照前校验权限、版本和对象摘要；提交时核对检查点版本、工作权、使用额度和变量 CAS。调度、实际取消、步骤状态和回执均由 M09 提交。

`project` 只计算本地节点输出。条件选择记录在 selected_edge，赋值提案绑定变量名及预期版本 0，分支跳过明确传播。普通汇合按节点标识排序，首个成功依赖 M09 的提交事件顺序，无序号时转入恢复错误。未知效果优先对账。WP-027 离线用例覆盖以上分支；首次 28 项通过、1 项损坏 IR 未映射领域错误，已在决策入口改为拒绝恢复，后续结果见本支运行记录。正式 M09 工作流接入和工程验收另行进行。

## 开源取舍

2026-12-30 核对 [LangGraph 发布](https://github.com/langchain-ai/langgraph/releases)、[1.3.6 就绪任务计算](https://github.com/langchain-ai/langgraph/blob/1.3.6/libs/langgraph/langgraph/pregel/_algo.py#L367)、[编译实现](https://github.com/langchain-ai/langgraph/blob/1.3.6/libs/langgraph/langgraph/graph/state.py#L1091)和[图验证用例](https://github.com/langchain-ai/langgraph/blob/1.3.6/libs/langgraph/tests/test_pregel.py)。[项目](https://github.com/langchain-ai/langgraph/blob/1.3.6/libs/langgraph/pyproject.toml) 声明 MIT 和 Python >=3.11。参考固定快照推导可运行集合的思路，直接复用仓库 M09 状态合同和既有校验器，不引入另一套运行时。
