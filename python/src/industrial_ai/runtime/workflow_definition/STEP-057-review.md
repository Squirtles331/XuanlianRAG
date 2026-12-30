# STEP-057 工作流独立复测

2026-12-30。WF-057 已修复。分支仅包含本工作包变更，未合入集成树，未执行 Docker 或外部服务测试。工程门禁继续等待上游和完整验收。

受控 M04 审批提供明确到期时间。校验授权人、时区、审批起止时刻，拒绝空的输入、预算及外发引用，并核对调试引用的语义和节点协议。原正例补入真实合同要求的到期字段，同时保留无期限的反例。6 项失败转绿，复测 43 项。

## 复用核对

核对 [SQLAlchemy 发布记录](https://github.com/sqlalchemy/sqlalchemy/releases) 与 [Connection 源码](https://github.com/sqlalchemy/sqlalchemy/blob/main/lib/sqlalchemy/engine/base.py)。沿用 SQLAlchemy 2.1.10 与 M04 发布读取端的同事务授权，调试许可和审批期限属于项目合同，在现有读写路径核对。 未增加依赖或使用外部执行服务。

## 复现

本分支 python 目录使用 Python 3.14.5，PYTHONPATH 指向同一工作树的 src。命令、实际退出码、失败明细、离线结果与 JUnit 见主工作区 deliverables/python26-workflow/057/ 下的独立时间戳目录。覆盖当前树已有的 WP-025 至 WP-029 单元用例。已运行 Ruff、格式、中文注释、架构和 mypy。PG 由主控另行验证。



20261230-214118-996-before 6 failed, 37 passed in 1.66s exit=1
20261230-214149-624-before 6 failed, 37 passed in 1.59s exit=1
20261230-214209-918-after 43 passed in 1.29s exit=0, exit=0, exit=0, exit=0, exit=0, exit=0
