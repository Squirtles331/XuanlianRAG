# S03 智能体注册工程报告（2026-12-29）

V3.0，WP-019，STEP-037 和 STEP-038。前置 STEP-036 已在 [S02 复验](../20261229-s02-a4fd64b/report.md)通过。验证提交 36442f3，Windows，Python 3.14.5，PostgreSQL 16.14 隔离实例，Redis 5.0.14.1 专用实例，随机虚构租户、权限和测试签名。未构建生产镜像。

[逐例结果和命令](results.json) 的 SHA256 为 a1185cf26a1a1b73d033e3182a7732fe27007953dca942ff404a24229872111e，含环境、冻结清单与锁文件摘要、节点名、时间、日志和 JUnit 指纹、构建制品、覆盖率和门禁退出码。原始日志保留在本机 deliverables/wp010-019-1229。所有下列结论引用本次记录，退出码均为 0。

## 实现与用例

- R-019、M05-R01、M05-R02 位于 src/industrial_ai/runtime/agent_registry/{contracts,service}.py、bootstrap/{app,agents}.py、interfaces/{agents,agent_responses}.py 和 migrations/versions/0007_agent_registry.py。独立库完成 0006 → 0007 → 0006 → 0007，回退只用空登记表。全量测试库从 0006 升级到 0007 并复测 WP-018 的先前表结构和迁移继承。
- 创建定义需当前项目写权，不自动授予对象权限。修订 expected_revision 对应最新修订序号，首次为 0。注销的 expected_revision 对应定义 row_version。validate 生成待审模板，M04 独立审批发布后才能登记用途。固定清单和当前指针均复核项目、策略、执行权及依赖。创建入口未配置可信身份解析器时返回 503。使用外部 Uvicorn 启动时需关闭原始访问日志。

|用例|轨道与证据|结果|
|---|---|---|
|TC-019-POS|OFFLINE，test_wp019_models，配置型和代码型策略、固定依赖与摘要|PASS|
|TC-019-NEG|OFFLINE，test_wp019_models、test_wp019_models_security，版本、策略、嵌套 Schema 和非法字段|PASS|
|M05-FUNC|CONTRACT，test_wp019_models_contract、test_wp019_http，输入输出、权限解析、九项路由契约、错误与幂等头。授权成功链路另见集成轨|PASS|
|M05-EDGE|SECURITY，test_wp019_models_security 的受控引用及注入边界，test_wp019_registry 补充同名、错配摘要、未发布、跨项目、并行双智能体、注销和撤权|PASS|
|TC-019-INTEGRATION-1|INTEGRATION，test_wp019_schema 四例及 test_wp019_registry 七例。PG 约束、CAS 并发、重放、审计失败回滚、HTTP 注册至退役、别名切换、历史固定和撤权|PASS|

## 缺陷与门禁

首次收集注册集成测试时缺服务模块，退出 2，加入服务后五例通过，补充两例后七例通过。DEF-010 涉及 JSON 非法数值错误分类和成功响应文档，修复后 HTTP 合同全部通过。静态检查首次暴露 RowMapping 类型和 SQL 断行问题，修复后 Ruff、格式、mypy 73 个文件、注释、架构、密钥、证据、冻结清单自测、离线构建、锁、92 个包许可证与 SBOM 均通过。离线组 1118、PG 组 157，共 1275 项，零跳过、零失败。整体行覆盖 93.60%，分支 85.90%。授权、状态机、预算、对账和联合发布分支仍低于建议值。pip-audit 仅做 dry-run，未查在线漏洞库，未执行远程 CI。

本包工程通过。S03 尚未完成，下一项为 STEP-039 任务运行权威。注册表不会执行模型或创建任务。未接入真实身份和收费模型，IN01、IN02 对应的三项外部验证仍阻塞。无客户数据、真实审批、外发、试点或生产部署。
