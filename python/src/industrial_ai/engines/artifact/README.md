# M23、M24、M25 独立交付

在组合根显式安装 `interfaces.delivery.delivery_router(factory)`。认证工厂按 Bearer 和 trace 创建同一个 PgAccess、MaterialEditor、ReviewGate、Delivery。默认应用不注册。审核端口必须核实签名、项目与审批角色，除此还要实时复核有效的模型回执、模板、快照和证据。存储端口按租户、项目、命令与摘要执行不可变写入和有界回读，只允许受控内部存储，返回私有文件号。命令未知结果转交 M09 对账，禁止对外暴露存储地址。

- `POST /api/v1/materials` 接收受控对象引用。按材料 ID 读取，按章节 PATCH 已确认的预览。提纲和生成计划仍由 M23 内部函数提供，需 M09 和授权模板接入。
- `POST /api/v1/materials/{id}/reviews` 固定当前版本，`POST /api/v1/reviews/{id}/decisions` 只接受签名引用。整改通过修改材料并重新审核完成。项目和对象分别鉴权。
- `POST /api/v1/materials/{id}/artifacts` 接受 revision 及 md 或 docx。按成果 ID GET 元信息和 download，POST publish 接收 report_id 和 proof，POST revoke 接收 revision。所有写命令要求 Idempotency-Key。按报告和格式登记一次。撤销后重发同一版式需要重新审核。
- `POST /api/v1/materials/runs` 由工业任务路由提供。需要工作台、固定为 writing 的发布入口、授权运行端口和幂等键。请求只带智能体、发布、用途、输入引用与摘要、截止时间。202 回执用于查询任务和订阅事件。生成结果仍需通过受控候选、人工编辑与审核流程。
- 本地只做隔离验证。候选成果迁移 0039 汇合自 0024 分出的 0035 和 0036，先后次序均可。只在基线 0024 或全新空库演练。正式迁移和历史候选库需单独评审。核对真实样张、Word 客户端版式、签章、对象存储和业务模板需要另行授权。

## 2026-12-30 选型

WP-057、058 复用标准库 [CPython 3.14.5 difflib](https://github.com/python/cpython/blob/v3.14.5/Lib/difflib.py) 与 [差异测试](https://github.com/python/cpython/blob/v3.14.5/Lib/test/test_difflib.py)，差异展示和版本冲突判断独立处理。WP-059 核对 [Pydantic 2.12.5 校验器](https://github.com/pydantic/pydantic/blob/v2.12.5/pydantic/functional_validators.py) 与 [模型验证测试](https://github.com/pydantic/pydantic/blob/v2.12.5/tests/test_model_validator.py)，沿用项目锁定版本，模型校验只负责结构，独立性和活跃版本由主库检查。WP-060 比对 [python-docx 1.2.0 文档接口](https://github.com/python-openxml/python-docx/blob/v1.2.0/src/docx/document.py) 和 [文档测试](https://github.com/python-openxml/python-docx/blob/v1.2.0/tests/test_document.py)。只需无外部关系的固定段落、编号和表格，采用标准库 XML 和 ZIP，避免引入未锁定依赖。测试使用合成资料与临时文件，不证明商业模板合规。
