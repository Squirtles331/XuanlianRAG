# V3.0 Python 分支兼容与上游并发修复复验

2026-12-30 · S02 至 S10 · 本机 Windows、PowerShell 7.7.0、Python 3.14.5、PostgreSQL 16、Redis 回环独占服务。使用对应提交中的合成夹具。正式台账只更新 M04、M05、M09 相关复验依据。没有真实审批、收费调用、容器、生产镜像、外发或生产操作。

## 实测结论

| 版本 | 离线 | 集成 | 合计 | 用途 |
|---|---:|---:|---:|---|
| [c8577e7 正式基线修复](pre.json) | 2447 | 439 | 2886 | 从 937e947 仅增加 M04 锁顺序修改和两项回归 |
| [4f8a767 组合演练](ordered.json) | 2721 | 512 | 3233 | 以上修复和 26 个顺序提交，仅在 rehearsal/python-ordered |

两套全量测试均无失败或跳过。按 JUnit 节点名和参数逐项对照，规范化夹具 UUID 后保留历史 2884 项。组合比修复基线多 347 项，包含上轮各分支原有 294 项和新增跨包 53 项。加上两项并发测试，本轮新增 55 项。表中两行、分步测试和复跑不可累加。

首次全量组合 c53cea9 在 2720 项离线通过后，集成出现 510 项通过、1 项失败。[失败摘录与原始日志哈希](failures.json)记录同键并发任务在 release_manifest 查询中的两次死锁报告。M09 创建在幂等命令之前经 M05 验证固定发布，M04 装载同租户快照时多个事务可按不同顺序取锁。保留租户筛选、权限、CAS 和原有事务，在 python/src/industrial_ai/platform/releases/pg_store.py 对七张表按稳定主键取行锁。新增 python/tests/{unit/test_wp018_lock_order.py,integration/test_wp018_lock_order_pg.py}。一个用例检查实际 SQL，另一个让两个事务设置不同扫描偏好，分别重入两次固定发布读取。扫描偏好不保证规划器一定选出不同计划。[并发专项](concurrency.json)额外复跑新 PG 用例及原 M09 用例 6 轮，均通过。该结果只覆盖已测路径。

[工程用例映射](review.json)列出 WP-018、019、020 的工程 Case 与实际模块。终态、事件和回执、执行中固定版本、审批过期、撤权、注册及发布切换均在正式基线重测。旧版本相关证据仅供追溯。S02 其他未变模块保留既有工程依据。执行图、工程状态值、外部验收状态和企业输入不变。

## 26 个包的分支和依赖

[文件来源表](selection.json)记录初次组合所取 140 个文件及来源分支，44 个路径有多个版本。对 editing、driver、workbench、calls、decisions 和 WP-025 单测做三方合并。保留主线记忆服务并补状态读取，保留 107 的策略矩阵、117 的审核门禁及各自最新的测试。后续衔接与测试加入后共 157 个变更路径。

[逐步复测与最终提交映射](queue.json)给出分支来源、直接前置、根阻塞、文件清单、每步迁移版本、命令、输出和测试节点。rehearsal/python-queue 从 937e947 起逐步装入，每步在独立测试库的同一条迁移链上核对实际 alembic_version 并跑该包测试。该树最终与 c53cea9 完全一致。随后在 c8577e7 上按相同顺序重放 26 个提交，每步文件与先前一致，最终树仅多上游的三个变更文件。逐步测试对应 rehearsal 字段，修复后重放的提交对应 after_prerequisite，后者在最终组合上做全量回归。

| 仍待通过 | STEP 顺序 | 数量 |
|---|---|---:|
| 082 | 095、107、109、111、113、115、117、121、123 | 9 |
| 048 | 049、051、053、055、057、059、061、063、065、067、069、071 | 12 |
| 048 和 082 | 119、125、127、129、131 | 5 |

初次组合出现六个迁移头，无法 upgrade head。仅调整 14 个未发布候选迁移的父版本，已进入主线的迁移内容未改。隔离链为 0024 → 0021 → 0027 → 0025 → 0026 → 0028 → 0029 → 0036 → 0022 → 0030 → 0033 → 0034 → 0035 → 0039 → 0031。版本号预留，不按数值推断父子关系。验证已从空库升级至唯一 head、退回 0024 再升级。降级会删除新表，只在可丢弃的专库演练。正式接入请从当时主线实际 head 开始。如果 048 先通过且工作流先行，应重新指定 0022 的父版本，后续接入另一链时一并复核，不能直接整批套用演练分支。

## 跨包变更与边界

- 095、107、125 对整页授权、资产签核和诊断回调后失效做复核。121 的纠错通过受信端口关联 131 的经验候选，同时核对作者和答复版本。123、127 复核原件分类、空间、引用、草稿版本及模板。
- 049 至 071 和 129 共用 M09 派发依据，协同目标必须是引用，固定外层发布、输入摘要和协同波次。M08 只决策。工作流初次夹具目录不全和一次空归档导入失败均保留在原始记录，真正的四项反例基于 e376fbc 复现。
- 109 至 119 把固定事实快照接入材料、审核和交付。缺失快照投影端口时收集失败，原始记录位于 deliverables/python26-materials/cm/20261230-220117-990。确认的事实、单位、证据、人工锁和中央审核持续受约束，授权变化后不得继续出件。
- python/src/industrial_ai/bootstrap/industrial.py 通过 create_app 的 industrial 参数按需装配，未提供的可信端口不启用。真实身份、预算、执行、签核和数据来源仍需部署端提供。覆盖重复路径、委派身份、重放、任务查询及撤权。修正 FastAPI 延迟展开路由的测试写法。

## 复现及尚未覆盖的工作

在对应提交的 python 目录使用锁定环境，设置 PYTHONPATH 为该树 python/src、INDUSTRIAL_ENVIRONMENT 为 test。按证据中 command 执行，`<run>` 替换为新的独立目录，-o 后的 addopts 值作为单个参数。PG 每批使用新建的本机独占库，INDUSTRIAL_TEST_PG_URL 与 INDUSTRIAL_DATABASE_URL 必须相同，完整集成另需独占的回环 INDUSTRIAL_TEST_REDIS_URL。保存命令、退出码、原始及路径脱敏输出摘要和 JUnit 节点。服务测试后停止。不要在共享环境执行。证据目录使用相对仓库根路径。

两树 Ruff、格式、mypy、中文注释、架构均通过。收到 Starlette TestClient 关于 httpx 的弃用提醒，保留现有锁文件。本轮未重跑覆盖率、供应链、SBOM、安全专项、压力、容器和真实模型验证。TC-024-E2E-1 仍需双智能体容器端到端，TC-041-INTEGRATION-1 仍需容器 Qdrant 和获批 Embedding。082 之后还须顺序复验索引删除、检索重排与 Context。每次正式接入都须复查直接前置及实际用例，26 项没有登记通过。

## 2026-12-30 源码与复用记录

按 [FastAPI 0.120.0 路由](https://github.com/fastapi/fastapi/blob/0.120.0/fastapi/applications.py)及[发布记录](https://github.com/fastapi/fastapi/releases)、[SQLAlchemy 2.0.44 事务](https://github.com/sqlalchemy/sqlalchemy/blob/rel_2_0_44/lib/sqlalchemy/engine/base.py)及[发布记录](https://github.com/sqlalchemy/sqlalchemy/releases)、[Alembic 1.17.2 迁移图](https://github.com/sqlalchemy/alembic/blob/rel_1_17_2/alembic/script/revision.py)及[发布记录](https://github.com/sqlalchemy/alembic/releases)核对装配和迁移行为。参考 [PostgreSQL 取锁执行器](https://github.com/postgres/postgres/blob/REL_17_STABLE/src/backend/executor/nodeLockRows.c)与[隔离用例](https://github.com/postgres/postgres/blob/REL_17_STABLE/src/test/isolation/specs/deadlock-simple.spec)。实际继续使用已锁定的 FastAPI 0.168.4、SQLAlchemy 2.1.10、Alembic 1.20.1、pytest 9.2.0。复用原生路由、事务、迁移图和版本检查。分组研究记录保存在组合树 runtime/workflow_engine/COMPATIBILITY.md、engines/writing/COMPAT-109-119.md 和 industry/assets/COMPATIBILITY-20261230.md。
