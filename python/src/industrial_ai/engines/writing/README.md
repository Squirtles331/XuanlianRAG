# M23 材料编写

在受权快照上调用 `outline_draft`，用受控存储保管结构化材料。读取端签发带摘要的对象引用，由 `MaterialStore.create` 在授权事务登记首版，`current` 在读取对象前后复核。M09 消费 `generation_jobs` 返回的逐章计划，任务、审批和模型调用不在写库事务内。装配时必须提供受控读端及模板、快照、原文、候选来源和操作员的实时检查。独立预开发只提供内部服务，未接通真实模板和生成任务。

2026-12-30 查看 [python-docx 1.2.0](https://github.com/python-openxml/python-docx/blob/v1.2.0/src/docx/document.py) 的段落、表格和文档保存接口，MIT，要求 Python ≥3.9。文件排版无法持有事实版本与审核状态。结构和事务沿用已锁定的 Pydantic、SQLAlchemy、M17 字面校验和标准库。未新增依赖。
