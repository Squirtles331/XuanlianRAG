# WP-038 多格式文档解析工程验收

2026-12-30 · V3.0 · S06 · STEP-075 / STEP-076

**工程通过，真实资料人工验收阻塞。** 代码 `fb4c4bd`，修订及完整复测 `ed6e82eeb94706abb7213b5de3fcf74fdcc03c50`。前置 [WP-037](../20261229-s06-ce98192/report.md) 的两个步骤已工程通过。合成样本随本次代码版本固定。没有发布清单、镜像或生产变更。

## 本次交付

- M12-R01、M12-R02、R-038 由 [解析目录](../../src/industrial_ai/knowledge/parser) 和 [隔离入口](../../src/industrial_ai/bootstrap/parse_worker.py) 实现。DocumentIR 第一版绑定租户、项目、空间、原版、来源、内容摘要和解析器 m12.1，包含 PageRef、Block、TableCell、标题路径和告警。
- [目录授权](../../src/industrial_ai/knowledge/catalog/service.py) 和 [受信装配](../../src/industrial_ai/bootstrap/knowledge.py) 复用当前主体及版本授权。经受信扫描分级后，工作进程以原主体的有效授权调用 `build_parser(engine, access, catalog).consume(event_id, checkpoint=...)`。从 knowledge.ready 定位原版，短事务读取后在事务外解析，提交前重新检查权限、原件和取消状态。
- [迁移 0012](../../migrations/versions/0012_parse_revision.py) 建立不可变解析修订、原版组合外键、唯一约束和防覆盖触发器。只有首次登记才在同一事务写入 knowledge.parsed。重放核对修订和摘要，禁止以错误结果覆盖历史。
- B03 复用 [资料接口](../../src/industrial_ai/interfaces/knowledge.py)。`GET /api/v1/documents/{document_id}/quality?version_id=...` 提供统计、警告和抽样位置，省略正文。`GET /api/v1/documents/progress?version_ids=...` 按请求顺序返回 1 至 20 个逗号分隔原版的目录状态与解析登记情况，逐项复核后整批交付。已扫描数与已解析数分别统计。没有登记时不推测后台任务的运行或失败状态。
- [合同快照](contracts.json) 归档 DocumentIR JSON Schema、资料 OpenAPI 及从实库读回的字段、约束和触发器。[实测记录](results.json) 的 files 列出代码、测试、依赖和配置文件。

## 工程用例与证据

|唯一用例|轨道|实测断言|结论|
|---|---|---|---|
|TC-038-POS|OFFLINE|六格式中文原值、多表、标题、页坐标、单元格与物理行|PASS|
|TC-038-NEG|OFFLINE|空白、乱码、加密、破损、纯扫描、超限、取消与不合法定位|PASS|
|TC-038-INTEGRATION-1|INTEGRATION|19 项实库测试覆盖扫描事件、并发重放、跨租户、撤权、旧版、回滚与质检|PASS|
|M12-FUNC|CONTRACT|PDF 多栏及跨页表头，Word 标题列表，Excel 缓存，CSV 方言，TXT 与 MD 行号，IR 往返、采样与告警|PASS|
|M12-EDGE|CONTRACT|断线网格、合并与重复表头、包装结构、加密、损坏、混合扫描、恶意压缩、路径、宏、外链及空结果拒绝|PASS|
|B03-E2E|E2E|本机真实 HTTP 服务、签名测试主体、项目与个人空间、上传隔离、分类、版本、下载、解析、批量进度、移除留存、撤权和审批|PASS|
|TC-038-HUMAN-2|HUMAN|IN03 缺客户授权、样本、分级、脱敏、保留与删除条件及人工复核|BLOCKED|

按执行图去重后，工程必需 6/6。各 Case 对应 results.json 的 cases 和 passed_tests，以零起始下标关联实际 JUnit 测试名及耗时。辅助安全测试单列。一个测试可验证多个断言，项目总数按实跑统计。未使用临时审批代替企业签核。

## 实测与复验

Windows 11、Python 3.14.5、PostgreSQL 16.14、Redis 5.0.14.1。仅回环独占临时实例，空库升级至 0012。使用真实 PostgreSQL 事务、私有文件、隔离进程和 Uvicorn，身份、资料、扫描与审批回执为合成夹具。所有回环服务已停止。

|最终执行组|通过|失败|跳过|耗时|退出码|
|---|---:|---:|---:|---:|---:|
|离线及历史回环切片|1735|0|0|60.66 秒|0|
|其余集成及 B03|308|0|0|108.64 秒|0|
|总计|2043|0|0|并行运行|0|

先在专用测试环境激活 .venv。设置 PYTHONPATH 指向 src 和项目根，COVERAGE_RCFILE 指向 tools/ci_coveragerc，离线组不配置数据库。集成组的 INDUSTRIAL_ENVIRONMENT 为 test，INDUSTRIAL_TEST_PG_URL 和 INDUSTRIAL_DATABASE_URL 必须指向同一个全新回环测试库，库名含 test，INDUSTRIAL_TEST_REDIS_URL 指向专用回环实例。两组使用独立的 COVERAGE_FILE。

```text
python -m alembic upgrade head
python -m coverage run -m pytest -o "addopts=-ra --strict-markers" tests/unit tests/security tests/contract tests/integration/kb_slice --junitxml=deliverables/wp038/ed6e82e/final-offline.xml -q --tb=short
python -m coverage run -m pytest -o "addopts=-ra --strict-markers" tests/integration --ignore=tests/integration/kb_slice --junitxml=deliverables/wp038/ed6e82e/final-pg.xml -q --tb=short
```

- regression 和 final-gates 保存执行时间、命令、输出、退出码与报告摘要。全量复验包括 WP-037 的 149 项、WP-011 与基础门禁的 26 项、私有注册表的 26 项。新增 WP-038 专项 171 项，另增加 2 项鉴权回归。未缩减先前用例，Starlette 对测试客户端的弃用警告保留。
- 锁一致性、离线构建、Ruff、格式、Windows 和 Linux 目标 mypy、中文注释、架构、密钥、冻结清单与四个失败夹具、历史证据、许可证、SBOM、数据库版本、JUnit 和覆盖报告检查均返回 0。Linux 只做静态类型检查。
- 合并覆盖率为行 9905/10569（93.72%）、分支 3197/3660（87.35%）。授权、状态机、预算、对账、联合发布分支仍低于项目建议的 90%，M25 无独立覆盖数据。普通覆盖率进程没有跟踪隔离入口。额外 8 次入口探测单列于 worker_smoke，覆盖该入口 40/49 行、8/10 分支，未计入主套件。
- 固定 [pdfminer.six 20260107](https://pypi.org/project/pdfminer.six/20260107/)，连同 cryptography、cffi、pycparser 逐一核对 PyPI 发行元数据和许可。四包锁内共 99 个分发文件摘要吻合，SBOM 覆盖 96 个公开依赖。发行元数据检查不涵盖全量在线漏洞审计，未执行远程 CI。
- DEF-021 至 DEF-031 的复现、根因、改动和复测分别保存在 [缺陷表](../../execution/DEFECTS.md) 与 results.json 的 defects、development、checks_before_commit、worker_smoke。保留首轮异常。初次许可证拒绝和批量映射缺注解未另存终端原文，最终门禁已复验。

## 边界和后续

- 单件 8 MiB，PDF 至多 256 页，单进程内存上限 384 MiB，解析超时 15 秒。正文和结构受限，最多 1 万块、5 万单元格、100 万字符。超限不写部分修订。
- 文本只接受 UTF-8 及其 BOM 形式。PDF 以文本层和正交线框表为主，混合扫描发出警告，纯扫描件明确拒绝。Word 无法可靠定位的嵌套或包装表格拒绝解析。Excel 只保留公式与已有缓存，缺失缓存须复核。没有调用 OCR 或其他模型。
- process 只做扫描分级。生产环境仍需接入可信身份、企业扫描及常驻事件消费者。后续清洗、索引和正式发布各有独立门禁。跳过 Docker，STEP-048、TC-024-E2E-1 与 G-S03-E 仍阻塞。
- WP-038 工程通过，S06 整阶段尚未通过。IN03 到位后才能开展真实人工验收。下一项可实施 STEP-077 清洗质量，本次未启动。
