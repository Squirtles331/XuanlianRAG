# N19 正式成果登记和任务回传

2026-12-30，WP-065 与 WP-060，隔离分支 `rehearsal/python-linkwf`，基线 `2657b70`，实现 `077f63b`。

## 调用约定

受信的任务执行端在最终提交事务之外调用 `publication.prepare_handover(artifacts, run_id, step_id, catalog=catalog, read=read)`。已有 M25 服务必须绑定该请求主体与同一数据库引擎。任务端在登记原派发时为本逻辑步骤固定 `command_id`，重试不可重新生成。它也是最终成果号和受控对象命令号。

`read(conn, run_id, step_id)` 需要在给定连接中复核主体、工作权、用途、预算、取消状态、固定发布与版本，返回 M07 编译件、M09 原始派发提议与 `PublicationDispatch`。命令同时指定原操作者、草稿号、命令号和完整材料审核定位。服务在准备文件前、准备过程中及正式提交时复查，不能仅凭通知中的正文、审批字段或缓存授权恢复。

1. M08 复查固定图、节点输入、材料、报告和证明引用。M25 回读草稿、核验原始文件及材料版本，M24 根据已登记的决定独立校验审批。缺失签核即中止。
2. 在数据库事务之外渲染、上传并回读不可变候选。准备完成时只有 `prepared.output` 和待登记操作，查询服务无法读取该候选。
3. M09 提交端在持有原运行工作权的短事务中传入 `prepared.output` 与 `prepared.record(conn, run_id, ref, digest)`。需要取得完整回执的流程执行端也可在同一事务中调用 `prepared.commit(conn)` 并将 `receipt.outputs()` 交给 N19 出口。选择一个入口登记。M24 重新验证真实签核，M25 写入成果与发布行，任务端继续在同一事务内写出结果并做最终租约检查。
4. 事务失败时，成果、发布及任务结果共同回滚。对象存储只保留不可见的候选，恢复时按原命令重新准备，已登记命令会重新授权并回读原结果。上传结果未知须按原命令对账。撤销的正式版本不得通过重放恢复。

既有 M25 `draft` 和 `publish` 签名不变。工作流调度方仍须提供上述 M09 读取端和父事务。当前 `WorkerRuntime._step` 只受理无父任务的单智能体运行，不能把工作流转换为该类任务来调用。未新增 HTTP 发布入口，未开启生产发布。

## 复用记录

本次按通用检索核对 [SQLAlchemy 发布](https://github.com/sqlalchemy/sqlalchemy/releases)、[事务实现](https://github.com/sqlalchemy/sqlalchemy/blob/main/lib/sqlalchemy/engine/base.py)和[回滚用例](https://github.com/sqlalchemy/sqlalchemy/blob/main/test/engine/test_transaction.py)。保留锁定的 SQLAlchemy 2.1.10，以已有连接登记成果，避免在任务回调内新开提交事务。参考 [Temporal SDK 1.38.0](https://github.com/temporalio/sdk-python/releases/tag/1.38.0) 的[活动结果处理](https://github.com/temporalio/sdk-python/blob/1.38.0/temporalio/worker/_workflow_instance.py)，直接复用 M09 的输出登记合同，不新增调度服务。查询 [Pydantic 实例重验测试](https://github.com/pydantic/pydantic/blob/main/tests/test_model_validator.py)和 [CPython 3.14.5 冻结数据类用例](https://github.com/python/cpython/blob/v3.14.5/Lib/test/test_dataclasses/__init__.py)，沿用项目 Pydantic 2.14.4 与标准库，不新增依赖。

## 验证

根目录 `deliverables/python-links/linkwf` 下保留原始证据。提交后的 `20261230-231917-593-after` 有 259 项定向离线测试通过，Ruff、格式、架构、中文注释和 mypy 均通过。主控执行 `20261230-231916-393` 有 22 项隔离 PostgreSQL 集成测试通过，含 4 项新增工作流用例。两组均有一条既有的 Starlette 测试客户端弃用警告。

`test_wp065_publication.py` 使用实际编译图、M08 派发、M24 审核登记、M25 DOCX 渲染和事务回滚。任务读取、独立签名来源和不可变对象存储采用测试环境合成夹具。没有实际生产签名、客户资料、外部模型、容器或企业系统操作。
