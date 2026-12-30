# Python 基础版并行开发与组合复验

2026-12-30，主控与工作流、材料、知识业务三条开发线。正式本地 `python` 基线为 a9f3ac3，代码树与 c8577e7 一致。相对前次 55844f1，本轮候选修改 56 个文件。正式台账、发布清单、依赖、迁移和工程结论没有变更。没有构建镜像。

## 基础版的使用范围

应用入口在 `rehearsal/python-ready4` 的 `python/src/industrial_ai/bootstrap/BASIC.md`。迁移到当前候选头并提供现有认证端口后，调用 `create_app(settings, agent_access=authenticate, industrial=IndustrialPorts.basic())`。默认配置维持原行为。接口统一在 `/api/v1` 下，认证来自服务端，写请求需要幂等键。验收样例见 `tests/integration/test_basic_composition.py`。

- 工作台 `GET /workbench` 可定位本项目本人近期任务、人工待办和异常。重试后只显示最新根运行。暂停、撤权或审批过期只隐去相应项。直接访问暂停项保留版本冲突语义，真实摘要漂移仍阻断读取。反馈需要配置来源核验，支持按运行和结果筛选本人记录以及将纠错转为经验候选。
- 流程编辑器可查看 20 类节点，基础装配启用 6 个控制节点。可保存、重开画布、分页读修订、校验、编译及回读结构。详见 `runtime/workflow_engine/EDITOR.md`。调试、发布、回滚和专业执行器需要另外装配。M09 检查点可按摘要恢复协同波次，交付回传仍要求中央审核和独立签核。
- 记忆召回处理全角半角设备编号且保留完整型号边界。可查看当前授权的策略订阅。暂无证据时可看资料概览，不能据此生成可确认的事实。规划按相同项目、诊断决定及事实快照确认提纲，撤签后阻止继续交付。
- 接入事实、快照及材料服务后可读取事实快照、修订列表、指定版本、章节对比、审核报告及有效成果。受控对象先经 `POST /materials/{id}/chapters/{chapter}/preview` 查看差异，再将 `preview_hash` 作为 `confirmed_preview` 提交 PATCH。底稿与候选标识均被绑定。旧摘要只允许重放已成功的原命令，新命令必须重新预览。
- 智能体受理需要配置固定入口和受信运行工厂，问答与提要需要 QuestionService。材料和正式出件还需对接业务对象库、规则、签核及 M24/M25 服务，不能将独立协议验证认作自动正式交付。未使用真实企业资料、审批、外发或付费模型。

## 实际测试

本地 Windows、PowerShell 7.7.0、Python 3.14.5、独立 PostgreSQL 16 与回环 Redis，测试使用合成数据。主控运行两轮组合验证和三组定向复测。所有最终命令退出码为 0。统计以 JUnit 节点为准，按普通测试和 integration 标记互补分组。各分路、复测及中间版本与最终版有重叠，不累加。

| 验证对象 | 实测通过 | 范围 |
|---|---:|---|
| 4b7e1dc 共用前置补丁 | 470 | WP-018 至 020，含暂停与恢复 |
| 5b056b5 工作流独立分支 | 188 | WP-025 至 036，迁移至 0035 |
| 1b46a39 知识业务独立分支 | 146 | WP-048、054 至 059、061、062，迁移至 0036 |
| 26a93ca 中间组合 | 3395 | 后续继续修复暂停、审批过期和预览一致性 |
| 2657b70 最终组合 | **3405** | 2855 项离线与 550 项集成，零失败、零跳过，较 55844f1 净增 59 项 |

[顺序、文件、命令和分路实测](queue.json) · [中间组合](intermediate.json) · [最终组合及新增实例](results.json) · [失败、原因与复测映射](failures.json) · [清理清单](cleanup.json)。本机原始 JUnit、命令、PG 和 Redis 启停日志及各开发线报告在工作区 `deliverables/python-basic/`，按树名和时间保存。保留 SHA-256，归档的纯文本使用统一换行和工作区占位符。最终候选 Ruff、格式、注释、分层和 mypy 通过。Starlette 测试客户端仍有 httpx 弃用提示。没有另行执行覆盖率、安全专项、供应链审计、锁刷新、SBOM、性能或灾备验证。

复测先在独立工作树检出目标提交。使用锁定环境，设置 PYTHONPATH 为该树 python/src，设置 INDUSTRIAL_ENVIRONMENT=test 和 PYTHONDONTWRITEBYTECODE=1，在 python 目录使用以下命令。不要指向在用数据库。集成轨临时库仅用于本轮测试，Redis 禁用持久化。初始化后设置 INDUSTRIAL_TEST_PG_URL 和 INDUSTRIAL_TEST_REDIS_URL，迁移阶段为 INDUSTRIAL_DATABASE_URL 指定同一个临时库。结束后停机并核对来源再清理。

```text
python -m pytest -q --tb=short -p no:cacheprovider
python -m alembic heads
python -m alembic upgrade head
python -m alembic downgrade 0024
python -m alembic upgrade head
python -m pytest -q --tb=short -p no:cacheprovider -o "addopts=-ra --strict-markers" -m integration
```

初测包括接口尚未实现、编辑器缺幂等头声明、测试绑定旧身份、设备编号匹配、空证据概览、暂停与审批过期等。WP-018 至 020 首次混合复测时 5 条离线合同误读了应用级 PostgreSQL 环境变量，2 条缺 Redis。改为仅对迁移注入应用数据库连接，运行测试时使用独立测试连接并启动 Redis 后，同一提交 470 项全过。见 DEF-092 至 DEF-095。原始失败记录保留。临时迁移验证仅覆盖本地空库升级、退回正式头 0024 和再次升级，未在预发或生产操作。

## 正式集成与剩余条件

1. 先运行 `python tools/validate_starter.py --self-test`。4b7e1dc 是基于 a9f3ac3 的独立 M04/M09 补丁，先复核 WP-018 至 020 和下游证据影响再集成。两个独立分支都从该补丁开始，只应用一次。
2. STEP-048 的 TC-024-E2E-1 缺容器验证。通过后可按图从 STEP-049 开始评估 `rehearsal/python-flow4` 的 12 个提交。STEP-082 的 TC-041-INTEGRATION-1 缺容器 Qdrant 和授权 Embedding，完成后仍需按图复验 STEP-083 起的知识链，再从 STEP-095 开始评估 `rehearsal/python-knowledge4` 的 9 个提交。
3. 两路均满足各自前置后，再逐项评估 STEP-119、125、127、129、131。完整候选 `rehearsal/python-ready4` 在公共补丁之上有 26 个独立提交，代码树与 602055f 一致。每步仍要独立满足其直接前置和正式 Case，不整批合入，不重复回放两路提交。旧演练库不能充当新基线。正式新增集成 0 项。未使用 Docker，未推送、合并主分支或部署。

## 复用与核查

2026-12-30 核对 [FastAPI 路由与请求参数](https://github.com/fastapi/fastapi/blob/0.120.0/fastapi/routing.py)、[FastAPI 发布](https://github.com/fastapi/fastapi/releases)、[SQLAlchemy 事务](https://github.com/sqlalchemy/sqlalchemy/blob/rel_2_0_44/lib/sqlalchemy/engine/base.py)、[异常类型](https://github.com/sqlalchemy/sqlalchemy/blob/rel_2_0_44/lib/sqlalchemy/exc.py)、[SQLAlchemy 发布](https://github.com/sqlalchemy/sqlalchemy/releases)、[Pydantic 模型校验](https://github.com/pydantic/pydantic/blob/v2.12.5/pydantic/main.py)与[版本发布](https://github.com/pydantic/pydantic/releases)。沿用已锁定的 FastAPI 0.168.4、SQLAlchemy 2.1.10、Pydantic 2.14.4 及既有测试栈。使用 MIT 许可库的原生受保护路由、事务和模型验证，按固定版本和实时权限补充项目规则。对照 [fastapi-pagination](https://github.com/uriyyo/fastapi-pagination/releases)、[sqlakeyset](https://github.com/djrobstep/sqlakeyset/blob/master/sqlakeyset/paging.py) 与 [Temporal Python 1.38.0](https://github.com/temporalio/sdk-python/blob/1.38.0/temporalio/worker/_workflow_instance.py)。分页需逐条复核来源，运行由 M09 管理，故未引入新服务或运行库。

## 测试后清理

主控逐一确认本轮独占临时目录、PG 16 停机状态和文件类型后移除 22 个测试库，释放 1,295,218,259 字节。相邻 251 份证据清理前后哈希一致。复查临时库残留 0，测试工作树与本轮证据目录内 Python 测试缓存 0。保留源码、依赖环境、测试报告和原始失败记录。
