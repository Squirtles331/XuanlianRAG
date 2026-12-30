# M08 工作流执行

## STEP-053

调用 `NodeCatalog(control_nodes())` 注册本地条件、并行、合并及赋值节点。变换器由部署端提供固定 mapper_ref 与已审核的纯映射端口。`decide(ir, snapshot, check=validate_payload)` 根据 M09 当前版本、输出引用和变量快照产生建议。受信调用者负责在读取快照前校验权限、版本和对象摘要；提交时核对检查点版本、工作权、使用额度和变量 CAS。调度、实际取消、步骤状态和回执均由 M09 提交。

`project` 只计算本地节点输出。条件选择记录在 selected_edge，赋值提案绑定变量名及预期版本 0，分支跳过明确传播。普通汇合按节点标识排序，首个成功依赖 M09 的提交事件顺序，无序号时转入恢复错误。未知效果优先对账。WP-027 离线用例覆盖以上分支；首次 28 项通过、1 项损坏 IR 未映射领域错误，已在决策入口改为拒绝恢复，后续结果见本支运行记录。正式 M09 工作流接入和工程验收另行进行。

## 开源取舍

2026-12-30 核对 [LangGraph 发布](https://github.com/langchain-ai/langgraph/releases)、[1.3.6 就绪任务计算](https://github.com/langchain-ai/langgraph/blob/1.3.6/libs/langgraph/langgraph/pregel/_algo.py#L367)、[编译实现](https://github.com/langchain-ai/langgraph/blob/1.3.6/libs/langgraph/langgraph/graph/state.py#L1091)和[图验证用例](https://github.com/langchain-ai/langgraph/blob/1.3.6/libs/langgraph/tests/test_pregel.py)。[项目](https://github.com/langchain-ai/langgraph/blob/1.3.6/libs/langgraph/pyproject.toml) 声明 MIT 和 Python >=3.11。参考固定快照推导可运行集合的思路，直接复用仓库 M09 状态合同和既有校验器，不引入另一套运行时。
