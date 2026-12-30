# STEP-049 工作流独立复测

2026-12-30。WF-049 已修复。分支仅包含本工作包变更，未合入集成树，未执行 Docker 或外部服务测试。工程门禁继续等待上游和完整验收。

处理器查找先验证节点副本，拒绝负重试次数、非法超时和不可索引的类型键。允许未连线草稿，拒绝悬空边、零预算标识和非 ASCII 版本。6 个新增反例修复前均失败，修后 14 项通过。

## 复用核对

核对 [Pydantic 发布记录](https://github.com/pydantic/pydantic/releases) 与 [BaseModel 源码](https://github.com/pydantic/pydantic/blob/main/pydantic/main.py)。沿用项目锁定 Pydantic 2.14.4 和现有合同，副本更新不保证再验证，跨边界显式 model_validate。 未增加依赖或使用外部执行服务。

## 复现

本分支 python 目录使用 Python 3.14.5，PYTHONPATH 指向同一工作树的 src。命令、实际退出码、失败明细、离线结果与 JUnit 见主工作区 deliverables/python26-workflow/049/ 下的独立时间戳目录。覆盖当前树已有的 WP-025 至 WP-025 单元用例。已运行 Ruff、格式、中文注释、架构和 mypy。PG 由主控另行验证。



20261230-213648-014-before 6 failed, 8 passed in 0.92s exit=1
20261230-213713-422-after 14 passed in 0.67s exit=0, exit=0, exit=0, exit=0, exit=0, exit=0
