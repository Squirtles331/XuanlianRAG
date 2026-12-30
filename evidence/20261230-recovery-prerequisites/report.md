# 前置复审及组合回归

2026-12-30，候选 8635a2f，PG 迁移 0017。负责人为主智能体及网关、运行、知识三组。全部测试数据为人工构造的虚构资料，未使用企业凭据、客户数据或付费服务。

- [完整命令、环境、退出码、原始输出摘要及用例名](results.json) 与[逐包工程结论](review.json)对应同一提交。默认离线 2,287 项通过，另 382 项未选中。另行执行两组集成测试 95 和 211 项通过，无跳过。Ruff、格式、中文注释、架构、mypy 均退出 0。运行集成时显式覆盖默认 marker 选择，独立库名 python_parallel_test，真实 PG16、Redis 5、回环 HTTP 与子进程。模型和审批使用受控测试输入，未计入真实 MODEL 或企业验收。
- WP016–018 的核对项见[网关和发布复审](../20261230-gateway/review.md)，最终组合实测包括 test_resolve_direct_dependency_requires_transitive_approval。WP013–015 已有证据及正式台账保留，核对 a4fd64b 与候选版本的 M01、M02 源码树分别同为 b02a668c 和 08181e54，目录前缀改变，未改对应实现。G-S02-E 的 28 个工程用例汇总。IN01、IN02 未提供。
- WP019–023 见[运行链](../20261230-runtime/review.md)。最终组合复验包含损坏命令回执、撤权与重放的新增反例。首次组合 674dff0 的 SQLAlchemy RowMapping 类型错误已由 bbb007f 修正。WP024 仅运行本机部分，TC-024-E2E-1 仍需容器，B12-E2E 旧证据不计入本次工程通过。
- WP037–039 见[目录、解析、清洗](../20261230-catalog/review.md)。真实 PG、本机受控原件、签名夹具、回环 FastAPI 和解析子进程，未宣称 S3 或客户验收。WP040 的 test_tc040_read_evidence_checks_every_child_and_parent 也已通过，额外边界复测单独记录。
- 复现从对应提交 python 目录启动。PYTHONPATH 设为本树 src，INDUSTRIAL_TEST_PG_URL 与 INDUSTRIAL_DATABASE_URL 指向相同的独占本地测试库，INDUSTRIAL_TEST_REDIS_URL 指向独占回环 0 号库。按 results.json 所列命令复现，-o 后的 addopts 整段为一个参数。离线不连接外部服务。测试客户端有 Starlette 弃用提示，没有改锁文件。
