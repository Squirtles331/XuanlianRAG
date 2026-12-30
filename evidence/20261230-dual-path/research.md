# 2026-12-30 独立选型与修复记录

## 工作流与协同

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

## 事实与材料

2026-12-30，核对 [CPython Decimal](https://github.com/python/cpython/blob/3.14/Lib/_pydecimal.py) 和 [十进制用例](https://github.com/python/cpython/blob/3.14/Lib/test/test_decimal.py)，沿用本地高精度上下文及一次最终舍入。参考 [SQLAlchemy 持久化](https://github.com/sqlalchemy/sqlalchemy/blob/main/lib/sqlalchemy/orm/persistence.py) 与 [并发版本测试](https://github.com/sqlalchemy/sqlalchemy/blob/main/test/orm/test_versioning.py)，保留本项目 PG 版本比较与授权事务。复用 [Pydantic 对象复验](https://github.com/pydantic/pydantic/blob/main/pydantic/main.py) 和 [pytest 夹具](https://github.com/pytest-dev/pytest/blob/main/src/_pytest/fixtures.py)。核对 [python-docx](https://github.com/python-openxml/python-docx/releases) 后保留现有 ZIP 渲染器，新增风险位于发布登记，不需额外排版依赖。锁定 Pydantic 2.14.4、SQLAlchemy 2.1.10、pytest 9.2.0 均为 MIT 许可，未引入新依赖。

## 知识与工业应用

2026-12-30 以公开通用关键词核对 GitHub 源码及发布记录。未传出项目代码，未新增依赖。

- WP048 及 WP054 查阅 [LangGraph PostgreSQL 存储实现 main](https://github.com/langchain-ai/langgraph/blob/main/libs/checkpoint-postgres/langgraph/store/postgres/base.py) 和 [发布记录](https://github.com/langchain-ai/langgraph/releases)。通用存储不掌握 M05 发布、实时 ACL、记忆来源和版本，保留现有受信端口与本地排序。
- WP054、WP066 参考 [SQLAlchemy PostgreSQL 编译测试 rel_2_0_44](https://github.com/sqlalchemy/sqlalchemy/blob/rel_2_0_44/test/dialect/postgresql/test_compiler.py) 和 [发布记录](https://github.com/sqlalchemy/sqlalchemy/releases)。使用已锁定的 SQLAlchemy 2.1.10 与项目既有事务和参数化 SQL，在临时 PostgreSQL 中核验授权及回执完整性。
- WP061、WP062、WP063、WP064、WP066 核对 [Pydantic 2.14.4 模型实现](https://github.com/pydantic/pydantic/blob/v2.14.4/pydantic/main.py)、[校验器测试](https://github.com/pydantic/pydantic/blob/v2.14.4/tests/test_model_validator.py) 和 [发布记录](https://github.com/pydantic/pydantic/releases)。复用项目已有模型、序列化快照及严格字段复验。跨域授权和签核仍由受信端口核验。
