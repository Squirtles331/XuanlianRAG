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

## 2026-12-30 工作流与协同边界复查

隔离分支 `rehearsal/python-mw` 从 `4f8a767` 开始。以下结果只覆盖合成输入下的定向测试，正式状态以工程台账为准。

| 工作包 | 处理和反例 | 提交 |
| --- | --- | --- |
| WP-025、026 | 同步注册拒绝异步和生成器处理器，编译约束空身份和跨分支结果冒用 | `48770dd` |
| WP-027、028 | 全终态汇合保留跳过项，拒绝冲突完成序号，授权前校验任务、意图和输入 | `48770dd` |
| WP-029、030 | 复核正式发布身份，同批调用使用相同的父主体和原始输入，每路步骤和意图各自独立 | `48770dd` |
| WP-031、032 | 交出局部图前固定语义，返回后核对真实图及授权。委派再次检查祖先、嵌套路径及额度 | `76f4d10` |
| WP-033、034 | 拒绝缺失或重复证据，已结算完整波次保留原始期限，未执行后缀仍需在授权期内 | `76f4d10` |
| WP-035、036 | 查询前核对委派与子账的唯一性及范围，策略、记忆画像和调试命名空间不得指向空标识 | `76f4d10` |
| WP-065 | 正式交付缺失任务、材料或签核身份直接拒绝，已登记后缺失成果身份要求对账 | `a022ea5` |
| WP-032、033、035 | 每次从数据库重建委派时，复核任务项、子运行、动作摘要、发布、子账和金额的关系列与 JSON 快照 | `9d754b1` |

### 技术取舍

本次通过通用关键词查阅 [CPython 3.14.5 执行器检查](https://github.com/python/cpython/blob/v3.14.5/Lib/inspect.py)、[拓扑排序](https://github.com/python/cpython/blob/v3.14.5/Lib/graphlib.py)及[拓扑用例](https://github.com/python/cpython/blob/v3.14.5/Lib/test/test_graphlib.py)，直接采用标准库的可调用对象分类和既有分层实现。核对 [Temporal SDK 1.38.0 发布](https://github.com/temporalio/sdk-python/releases/tag/1.38.0)及[子流程激活处理](https://github.com/temporalio/sdk-python/blob/1.38.0/temporalio/worker/_workflow_instance.py)，参考其子流程关联方式。项目由 M09 独占运行状态，无需额外工作流服务。

核对 [Pydantic 维护版本](https://github.com/pydantic/pydantic/releases)、[模型复制接口](https://github.com/pydantic/pydantic/blob/main/pydantic/main.py)、[实例重校验测试](https://github.com/pydantic/pydantic/blob/main/tests/test_model_validator.py)及 [SQLAlchemy 事务接口](https://github.com/sqlalchemy/sqlalchemy/blob/main/lib/sqlalchemy/engine/base.py)。保留项目锁定的 Pydantic 2.14.4 和 SQLAlchemy 2.1.10，在委派、结果与策略边界重验实例。读取同一行的约束列和快照，不引入新表、事务管理器或运行依赖。

### 证据与限制

证据根目录为 `deliverables/python-continue/mw`。每批实际命令、退出码和日志分别位于 `environment.txt`、`offline.log` 与 `offline.xml`。汇总及首个断言差异见 `TEST-REPORT.md`。

| 批次 | 修前目录与失败数 | 修后目录与离线通过数 |
| --- | --- | --- |
| 工作流 | `20261230-222851-480-before`，17 | `20261230-222956-041-after-030`，164 |
| 协同及交付 | `20261230-223152-477-before-036-065`，25 | `20261230-223318-806-after`，188 |
| 委派读取 | `20261230-223449-847-before-rows`，6 | `20261230-223505-110-after-rows`，194 |

在已提交版本 `9d754b1` 再跑一次定向离线测试，`20261230-223538-277-clean-9d754b1` 共 194 项通过。各轮重复用例不累计。最后一批同时通过 Ruff、格式、中文注释、架构和 mypy 检查。新增 `tests/integration/test_wp033_collaboration.py::test_replay_refuses_inconsistent_assignment_without_new_charge` 三项参数化 PG 回归，由主控单独执行并保留凭据。此处不计入 PG、容器、实际业务签核或模型验收。
