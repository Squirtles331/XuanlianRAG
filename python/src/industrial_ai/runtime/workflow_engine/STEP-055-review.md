# STEP-055 工作流独立复测

2026-12-30。WF-055 已修复。分支仅包含本工作包变更，未合入集成树，未执行 Docker 或外部服务测试。工程门禁继续等待上游和完整验收。

父检查点与等待通道不匹配时，在调用读取端口之前拒绝。额度和输出的空 UUID 进入对账，授权耗尽租期后不再登记新命令。新增 7 个反例从失败转为通过，复测共 41 项。

## 复用核对

核对 [Temporal Python SDK 1.38.0](https://github.com/temporalio/sdk-python/releases/tag/1.38.0)、[工作流任务处理](https://github.com/temporalio/sdk-python/blob/main/temporalio/worker/_workflow_instance.py) 与 [工作流操作](https://github.com/temporalio/sdk-python/blob/main/temporalio/workflow/_workflow_ops.py)。参考事件决定恢复路径的边界，继续由 M09 持有任务和回执，避免再部署独立调度器。 未增加依赖或使用外部执行服务。

## 复现

本分支 python 目录使用 Python 3.14.5，PYTHONPATH 指向同一工作树的 src。命令、实际退出码、失败明细、离线结果与 JUnit 见主工作区 deliverables/python26-workflow/055/ 下的独立时间戳目录。覆盖当前树已有的 WP-025 至 WP-028 单元用例。已运行 Ruff、格式、中文注释、架构和 mypy。PG 由主控另行验证。



20261230-214016-174-before 7 failed, 34 passed in 1.85s exit=1
20261230-214031-634-after 41 passed in 1.06s exit=0, exit=0, exit=0, exit=0, exit=0, exit=0
