# 混合交付图与协同节点衔接

2026-12-30，隔离演练基线 `e376fbc`，WF-N04 实施提交 `8e27a6a`。本轮处理工作流、协同计划与 STEP-129 正式交付编排之间的合同。未解除正式工程前置。

## 分支取舍

- STEP-061 至 071 的 M07 基线来自较早的 STEP-051。保留 STEP-057 新增的工作流命令操作名、权限参数、审批时间检查和 STEP-049、051 对节点及固定端口的复核。
- STEP-129 对驱动器增加专业执行器探测和服务派发。组合时保留 STEP-059 的待办、控制路径与输入复核，以及 STEP-055 的到期检查与等待通道区分。
- 混合图向 N04 交付 `goal`，业务值为本计划已授权的规范 UUID 文本。入口先检查长度，M08 派发前复核格式和非空标识，M10 对照计划目标、当前授权范围、固定配置与额度。固定模式没有 N04，仍按其原始入口合同运行。

## 运行端口

M09 在原事务内调用 `workflow_engine.collaboration.advance_collaboration`。受信的 `read` 以当前主体、父运行、节点发生号和工作权读取固定编译件和已登记批次。事件只能定位目标，不得从 HTTP 反序列化为授权、批准或执行提议。

适配器核对唯一节点、专业派发槽、执行器版本、编译摘要、参数指纹、许可及目标。持有计划锁后，M10 再将实时读取的外层发布和 IR 与 M09 固定值比对，防止多个工作流复用相同计划配置。M10 负责波次决策，M09 继续登记权威任务，M02 负责真实额度。重复唤醒使用同一批次，只有完成且无需人工介入的结论可通过 `NodeDecision.outputs()` 进入写作步骤。

## 复用与实测

本次核对 [Temporal Python SDK 1.38.0](https://github.com/temporalio/sdk-python/releases/tag/1.38.0)、[工作流任务处理](https://github.com/temporalio/sdk-python/blob/1.38.0/temporalio/worker/_workflow_instance.py)、[恢复及子流程测试](https://github.com/temporalio/sdk-python/blob/1.38.0/tests/worker/test_workflow.py) 与 [Pydantic 模型校验](https://github.com/pydantic/pydantic/blob/main/tests/test_model_validator.py)。继续复用项目已锁定的 Pydantic 2.14.4、SQLAlchemy 2.1.10 及 M07、M08、M09、M10 合同，避免引入第二套调度与任务状态。

主工作区 `deliverables/python26-workflow/compat/` 各运行目录包含环境、命令、返回值、原始日志和 JUnit。使用 Python 3.14.5，修后测试集覆盖 WP-025 至 WP-036 及 WP-065。

| 执行目录 | 说明 |
| --- | --- |
| `20261230-220141-259-before` | 初次测试中的目录只适合编译，三个例子被测试夹具提前拦截。改用实际内置控制执行器。 |
| `20261230-220405-871-before` | 从子目录导出源码导致空归档，导入失败。保留原日志，不计为产品缺陷。 |
| `20261230-220440-680-before` | 从工作树根目录对 `e376fbc:python/src` 生成只读源码归档，PYTHONPATH 指向归档，复核真实导入路径后重演。四个反例均实际未拒绝。 |
| `20261230-220408-909-after` | 修后 148 项离线测试通过，其中含 14 项跨包用例。Ruff、格式、注释、架构、mypy 全部通过。 |

专用 PG 用例为 `tests/integration/test_compat_workflow_collaboration.py`。覆盖双波次、重复唤醒、写作节点消费和外层发布或 IR 错配。由主控统一记录 PG 结果。授权、预算和子运行端口使用合成夹具，尚无真实模型、企业服务、生产签核或 Docker 验收。
