# STEP-051 工作流独立复测

2026-12-30。WF-051 已修复。分支仅包含本工作包变更，未合入集成树，未执行 Docker 或外部服务测试。工程门禁继续等待上游和完整验收。

固定节点的授权快照曾可新增输入和输出字段。现在独立核对两侧 additionalProperties 和声明类型，错误定位包含节点及端口。动态端口沿用受信合同，两个反例修复前失败，修复后共 25 项通过。

## 复用核对

核对 [CPython 3.14 graphlib](https://github.com/python/cpython/blob/3.14/Lib/graphlib.py) 及 [test_graphlib](https://github.com/python/cpython/blob/3.14/Lib/test/test_graphlib.py)。继续复用标准库 TopologicalSorter 和既有 M07 节点目录，拓扑校验之外仍需检查业务端口与绑定。 未增加依赖或使用外部执行服务。

## 复现

本分支 python 目录使用 Python 3.14.5，PYTHONPATH 指向同一工作树的 src。命令、实际退出码、失败明细、离线结果与 JUnit 见主工作区 deliverables/python26-workflow/051/ 下的独立时间戳目录。覆盖当前树已有的 WP-025 至 WP-026 单元用例。已运行 Ruff、格式、中文注释、架构和 mypy。PG 由主控另行验证。



20261230-213819-613-before 2 failed, 23 passed in 1.17s exit=1
20261230-213833-878-after 25 passed in 0.80s exit=0, exit=0, exit=0, exit=0, exit=0, exit=0
