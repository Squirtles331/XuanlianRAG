# 工作流编辑、重开与协同恢复

2026-12-30，隔离分支 `rehearsal/python-basewf`，基线 `55844f1`。定义服务与发布服务必须由组合根绑定到当前项目和同一请求身份。所有路径相对 `/api/v1`。

## 编辑流程

1. `POST /workflows` 用 `workflow_key` 和 `name` 新建定义。返回的是登记回执。对象权限须独立配置，未授权前无法读取或保存。
2. `GET /workflows` 分页选取可见工作流。用返回的标识请求 `GET /workflows/{workflow_id}`，响应的 `workflow` 包含最新行版本，`latest` 是已保存的完整草稿。新定义的 `latest` 为 null。
3. `POST /workflows/{workflow_id}/revisions` 提交 `expected_revision` 和完整 `revision`。前者取刚才的 `workflow.row_version`。布局放在 `revision.layout`。只移动节点时可沿用语义版本，修改业务图须更新语义版本。保存冲突后应重新打开并对比修改。
4. `GET /workflows/{workflow_id}/revisions?limit=20` 按修订号倒序返回摘要。每页最多 50 条，下一页传入返回的 `next_cursor`。版本游标不包含自身。用选中项的 `revision_id` 请求 `GET /workflows/{workflow_id}/revisions/{revision_id}`，回读该版原始布局和业务定义。历史修订上的 `row_version` 是本次读取时的定义版本。
5. `POST /workflows/{workflow_id}/validate` 和 `POST /workflows/{workflow_id}/compile` 传入选中的 `revision_id`。前者返回定位信息，后者固化编译件。用 `GET /workflows/{workflow_id}/revisions/{revision_id}/compilation` 回读次序、依赖、输出端口及摘要。服务重新解析权限并校对已存指纹。未保存对应编译件时返回 409。
6. 启用调试端口后，`POST /workflows/{workflow_id}/debug` 可传入 `revision_id`、`mode=validate` 和可选的 `node_id` 生成静态调试计划。计划不启动任务，不产生正式验收凭证。

带请求体的操作统一要求 `Idempotency-Key`。校验及调试计划没有业务写入，每次均重新授权。已登记的保存命令原样重放不会产生第二个修订。响应沿用受保护路由的 `Cache-Control: no-store`。

## 协同与交付

M09 为计划发生号保留 `PlanRevision.checksum`。工作进程重启后可将该摘要交给 `advance_collaboration`，由 M10 从当前授权范围、根运行、父运行和节点发生号定位修订。计划头变化、快照损坏、权限收回都阻止恢复。实际委派仍先锁定计划头并查重，恢复不重建已登记子账。

N04 与 N19 通过 `resolve_service` 查验同一固定图的调度批次和执行器。`deliver_dispatch` 的受信读取端在同一事务中两次按任务和步骤返回固定图、M09 已提交提议及授权材料定位。M24 必须复查真实独立签核。M25 登记后 `Handover.outputs()` 仅映射成果标识，由 M09 提交到出口。离线测试以合成任务和签核端口覆盖协议，没有实际审批、真实出件或模型调用。

## 研发记录

- WP-025、026、029 采用已锁定 FastAPI 0.168.4 和 SQLAlchemy 2.1.10。核对 [FastAPI 维护版本](https://github.com/fastapi/fastapi/releases)、[路由实现](https://github.com/fastapi/fastapi/blob/master/fastapi/routing.py)和[查询参数与 OpenAPI 测试](https://github.com/fastapi/fastapi/blob/master/tests/test_tutorial/test_query_params_str_validations/test_tutorial011.py)。沿用受保护路由和修订版本唯一索引，无新增依赖或迁移。
- WP-031、035、065 核对 [SQLAlchemy 维护版本](https://github.com/sqlalchemy/sqlalchemy/releases)、[受控查询实现](https://github.com/sqlalchemy/sqlalchemy/blob/main/lib/sqlalchemy/sql/selectable.py)、[Temporal Python SDK 1.38.0 子流程处理](https://github.com/temporalio/sdk-python/blob/1.38.0/temporalio/worker/_workflow_instance.py)及 [Pydantic 实例复核用例](https://github.com/pydantic/pydantic/blob/main/tests/test_model_validator.py)。保留 Pydantic 2.14.4、SQLAlchemy 和 M09 事务边界，无新增任务状态库。

证据位于 `deliverables/python-basic/basewf`。编辑器 `ca7a904` 和幂等键声明修复 `378b0be`、计划恢复 `a9dc0ed`、正式回传 `c756235` 分开提交。修前分别有 8、1、7 项离线失败。编辑器首次 PostgreSQL 请求有 2 项因缺少必需请求头失败，修复后主控在 `20261230-225420-409` 复测 5 项通过。最后一次定向离线及 Ruff 结果见 `20261230-225543-660-after-delivery`，共 219 项通过。跨包提取派发校验后的 PostgreSQL 和正式阶段验收由主控另记。
