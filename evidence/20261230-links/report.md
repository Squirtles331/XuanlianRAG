# Python 基础版业务贯通及数据库连接回归

2026-12-30 · 本次范围为 26 个隔离候选、应用生命周期及测试基础设施。正式新增集成 0 项。未修改执行图、台账或验收门槛。

## 代码和分支

- [候选 2ac58ad](https://github.com/Squirtles331/XuanlianRAG/tree/2ac58ad/python) 是当前完整组合。最初顺序重放至 c332769，与并行组合 d1ef2ad 的 Python 树一致。此后只增加缺陷登记、测试连接回收及 API 关闭处理。正式 python 分支只同步已具备的实现、证据修订和公共连接修复，业务模块保持隔离。
- [逐项清单](queue.json) 记录生成候选时的分支快照、每项修改路径、直接前置和提交。知识独立线 9 项，工作流和协同线 12 项，两线汇合 5 项。清单里的 remote_verified 是首次发布快照。后续版本见[复测记录](shutdown-retest.json)。
- 入口见候选分支的 [BASIC.md](https://github.com/Squirtles331/XuanlianRAG/blob/2ac58ad/python/src/industrial_ai/bootstrap/BASIC.md)。会话按本人和固定发布分页查询，只有 M09 已成功提交且当前授权有效的答复能提交反馈。独立审核只通过显式脱敏授权核验纠错依据，不能重开他人的私有会话。
- M17 核验的引文经 knowledge/parser/facts.py 绑定 M22 候选，industry/assets/facts.py 按 I02 字典检查口径。确认、签核、快照、问卷、诊断、规划和 M23 草稿复用同一证据。未知量保持未知。测试覆盖锁定、重复请求、撤销和历史读取。
- [从规划出稿](https://github.com/Squirtles331/XuanlianRAG/blob/2ac58ad/python/src/industrial_ai/engines/artifact/PLANNED-DELIVERY.md) 采用独立装配，避免 STEP-119 反向依赖 STEP-127。真实 PG 测试以同一批资料生成可下载的 Markdown 草稿，同时保留审核阻断，另外核对 DOCX 正文。
- [工作流交付](https://github.com/Squirtles331/XuanlianRAG/blob/2ac58ad/python/src/industrial_ai/runtime/workflow_engine/PUBLICATION.md) 先上传暂存对象，在 M09 终态事务中登记 N19 输出，登记前复核 M24 和 M25。仍须提供实际派发、持有权、对象存储及独立签核。只用了合成授权和测试对象。

## 测试和失败复测

环境为 Windows PowerShell 7.7、Python 3.14.5、环回 PostgreSQL 16 和 Redis。下列结果按版本分开统计，各次运行不累加。JSON 记录命令、提交、时间、退出码、日志和 JUnit 摘要。成功且无输出的 mypy 日志长度为零。

| 范围 | 实际结果 | 证据 |
|---|---|---|
| 规则、前置与分支拆分 | 静态自检通过，WP-018 至 024 共 819 项，知识线 152 项，流程线 188 项通过，迁移回退至 0024 再升级 | [启动](starter.json)及[分支](queue.json) |
| 开发初测 | 反馈入口缺失、Markdown 转义断言错误，修复后复测 | [失败明细](failures.json)及[中间版](intermediate.json) |
| c332769 | 离线 2893、集成 567，共 3460 项通过，较 2657b70 增加 55 项，未移除旧用例 | [逐项结果](results.json) |
| GitHub 首次 CI | 证据核对失败，WP-017 因 PostgreSQL 连接不足 5 项失败，540 项通过 | [原运行](https://github.com/Squirtles331/XuanlianRAG/actions/runs/52781694514)及[复测](ci-retest.json) |
| 两分支第一次修复 | 逐项核实 21 条记录并保留两处知识联验，临时引擎使用 NullPool。两分支 71 份归档校验通过，GitHub 各 7 个作业成功 | [核对](reconciliation.json)、[9481b65](https://github.com/Squirtles331/XuanlianRAG/actions/runs/52783340323)、[a2d9cf6](https://github.com/Squirtles331/XuanlianRAG/actions/runs/52783256616) |
| 连接上限 40 | a2d9cf6 有 74 项失败、472 项通过，数据库另记录 86 次连接上限错误。应用结束后闭包仍持有连接池。在 FastAPI 生命周期结束时释放自有引擎。63b4176 的双应用、PG 持久化及 WP-017 合计 17 项通过 | [失败节点和专项](ci-retest.json) |
| 2ac58ad | 同一上限下 547 项集成与另组 2915 项全部通过，JUnit 无跳过。总计 3462 项，新增两项资源回收回归。此前 74 个失败节点已复测，无连接上限错误 | [逐项结果](shutdown-retest.json)及[远程运行](https://github.com/Squirtles331/XuanlianRAG/actions/runs/52783957458) |

本机未启动 Docker。远程 push 按仓库既有配置自动运行服务容器。两组执行范围按 CI 拆分，知识库环回测试在 Windows 组。Ruff、格式、中文注释、架构、mypy、密钥扫描、规格和归档核对通过。FastAPI 测试客户端保留一条 httpx 弃用警告。覆盖率与依赖检查仅以对应远程作业为准，未作独立 SBOM 或生产制品验收。数据库已停机后按来源、路径、状态和文件类型清理，核对相邻证据未变，见[清理记录](cleanup.json)。

## 依赖与恢复

2026-12-30 对照 GitHub 发布和实现，沿用锁定的 MIT 依赖 [FastAPI 0.168.4](https://github.com/fastapi/fastapi/blob/master/tests/test_router_events.py)、[Pydantic 2.14.4](https://github.com/pydantic/pydantic/blob/main/pydantic/main.py)、[SQLAlchemy 2.1.10](https://github.com/sqlalchemy/sqlalchemy/blob/main/lib/sqlalchemy/pool/impl.py) 和[事务接口](https://github.com/sqlalchemy/sqlalchemy/blob/main/lib/sqlalchemy/engine/base.py)。复用应用生命周期、引擎释放、Schema 和现有 M09，不引入新运行服务。未上调连接上限，生产池配置不变。

恢复先运行 `python tools/validate_starter.py --self-test` 和 `python tools/check_evidence.py`。应用关闭改动影响 API 进程和 PG 资源释放，正式准入时按当前 SHA 复核受影响集成证据。公共暂停处理 e1f0011 和问答历史 766f975 只取一次。STEP-048 的 TC-024-E2E-1 等容器端到端，STEP-082 的 TC-041-INTEGRATION-1 等容器 Qdrant 及授权 Embedding。随后复核 083 起知识链和 STEP-090、092，按清单逐步核验，最后处理 119、125、127、129、131。真实企业输入、外部模型、签核、生产出件和部署均未执行。不得以这批回归替代工程前置、正式验收或业务批准。
