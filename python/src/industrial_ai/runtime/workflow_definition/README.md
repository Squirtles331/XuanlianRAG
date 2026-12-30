# M07 工作流定义

## STEP-051

调用 `Compiler(catalog, limits=..., resolve=...).compile(workflow_id, revision)` 生成脱离布局的 CompiledIR，包含有序拓扑、前驱、声明输出类型、节点协议与授权摘要。部署端 resolve 必须核验清单、动作、预算、用途和子调用闭包后按本次节点指纹返回 Permission，未提供时专业节点拒绝编译。正式成果必须绑定中央门禁，发布及运行仍须独立授权。

表达式为封闭的 JSON 树，叶子是 ref 或 const，操作符通过 op 和 args 组合。可引用 input、vars、nodes.<id>.output 三种来源。只有先行且支配目标的输出能作为必需值。分支缺失通过 optional、use_default 及同型 default 显式处理。条件边最后必须有唯一默认边。错误以 InvalidFlow.issue 返回首个失败的节点、边、端口和字段。使用 Python 3.14 graphlib 进行有界图检环与排序，不执行节点。调研范围见本页开源调研。

WP-026 的单元用例覆盖跨分支引用、递归、节点撤权、端口、恶意表达式、单写冲突和稳定摘要。编译入口及发布持久化由后续 STEP-057 对接。

## STEP-049

- `NodeCatalog()` 注册全部 N01 至 N20 协议，默认启用纯输入和输出投影。组合根通过 `Registration` 明确传入受审执行器及精确版本。缺少执行器时可保存草稿，运行前必须拒绝。不得通过 DSL、导入路径或 HTTP 注册执行器。
- 由经过身份校验的凭据与请求追踪号创建 `WorkflowRegistry(engine, access, catalog)`，组合根可接入 `workflows_router(factory)`。使用 GET /api/v1/node-types、GET 或 POST /api/v1/workflows、POST /api/v1/workflows/{id}/revisions 和 GET /api/v1/workflows/{id}/revisions/{revision_id}。写请求需要幂等键，追加时提供 expected_revision。
- 工作流键在租户内唯一。定义、版本、布局和回执按租户项目绑定，创建不自动添加对象 ACL。修订使用显式封闭的业务输入输出 Schema、固定节点版本、受限配置和独立布局字段。语义版本号使用三段数字，布局可以在同一语义版本追加新修订，图改变时须升级语义版本。目录摘要固定协议，未启用节点的处理器不进入摘要。
- 本支独立迁移 0022 下接 0017，集成前由主线协调版本。新增离线及专用 PG 用例位于 tests 下的 test_wp025_workflows.py。Windows Python 3.14.5 离线 8 项通过，PG 与正式工程前置另行记录。整体验收和发布仍须满足 STEP-036、038、048 等依赖。

## 开源调研

2026-12-30 对照 [NetworkX 发布](https://github.com/networkx/networkx/releases)、[3.6.1 支配算法](https://github.com/networkx/networkx/blob/networkx-3.6.1/networkx/algorithms/dominance.py)、[不可达与环用例](https://github.com/networkx/networkx/blob/networkx-3.6.1/networkx/algorithms/tests/test_dominance.py)和 [CPython 3.14 graphlib](https://github.com/python/cpython/blob/3.14/Lib/graphlib.py)。[NetworkX 3.6.1](https://github.com/networkx/networkx/blob/networkx-3.6.1/pyproject.toml) 声明 BSD-3-Clause 和 Python >=3.11,!=3.14.1。P0 有界无环图可以直接使用标准库拓扑排序和前驱集合交集，保留项目特有的端口、版本与审批约束。复用已锁定的 Pydantic、SQLAlchemy、FastAPI，未安装额外框架。
