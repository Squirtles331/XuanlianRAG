# 规划材料的草稿交付

2026-12-30，STEP-111、113、117、119 和 127 的跨模块实现，供组合根显式启用。

## 调用方式

`POST /api/v1/materials/from-plan` 使用 Bearer 凭据和 `Idempotency-Key`。请求体为 `WritingRequest`，指定运行、材料、行业、业务类型、固定模板版本及摘要、固定快照编号及摘要，以及 md 或 docx 格式。诊断与建设类请求仍须符合业务所需的诊断、规划及真实授权。

组合根从本次认证对应的 `Delivery` 构造 `PlannedDelivery(planning, delivery, put, matches)`。规划目录必须共用同一数据库和身份。材料库的检查端口使用 `SnapshotBinding(snapshots.material_values, sources)`，同时在中央审核中用 `binding.review` 包装受信规则端。来源端须检查模板、任务及对象是否仍有效。put 要以服务端命令号不可变地保存完整规划请求与材料，重放只能返回原引用。matches 从受控对象和业务授权回读原绑定。两项能力都不能由请求者自行指定。

返回值含 revision、review 和 artifact。审核报告可以包含待补、语义结果缺失等阻断项。用 `GET /api/v1/artifacts/{id}/download` 读取带草稿标记的文件。此操作不签核、不发布。中途失败后可用原请求和原幂等键重试，正文登记、报告及草稿各自核对原始版本。已存在后续人工修改时需转入该修订的编辑与审核流程。

## 复用与验证

核对 [SQLAlchemy 事务源码](https://github.com/sqlalchemy/sqlalchemy/blob/main/lib/sqlalchemy/engine/base.py)及[发布](https://github.com/sqlalchemy/sqlalchemy/releases)、[Pydantic 对象校验](https://github.com/pydantic/pydantic/blob/main/pydantic/main.py)及[发布](https://github.com/pydantic/pydantic/releases)、[FastAPI 路由](https://github.com/fastapi/fastapi/blob/master/fastapi/routing.py)及[发布](https://github.com/fastapi/fastapi/releases)。复用已锁定的 MIT 依赖 SQLAlchemy 2.1.10、Pydantic 2.14.4 和 FastAPI 0.168.4，沿用既有 Materials、SnapshotBinding、ReviewGate 和 Delivery。只补业务适配，外部对象等待期间不占用数据库连接。

Python 3.14.5 上提交 9c24ef2 的离线回归 113 项通过，包含 8 项应用端口反例。首轮 PostgreSQL 演练 Markdown 校验未考虑小数点的显示转义，1 项失败，1 项通过。改为校验实际转义字面，DOCX 解包核对正文，复测 2 项均通过。记录位于 `deliverables/python-links/linkdoc`。组合根逐请求鉴权测试在完成装配的分支单独执行。使用合成授权和临时对象，未测试真实企业签核或外部模型。
