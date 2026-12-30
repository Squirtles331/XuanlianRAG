# WP-039 清洗质量工程验收

2026-12-30 · V3.0 · S06 · STEP-077 与 STEP-078 · Python 研发及本机验证

**工程验收通过。真实资料人工验收仍阻塞。** 代码、合成数据及测试版本为 `a4be4e7d910c7aa9a9e28b0085f1bd1cfa84c10a`，清洗规则 m13.1，迁移 0013。前置 [WP-038 解析与质量查询](../20261230-s06-ed6e82e/report.md) 两步已工程通过。没有发布清单、容器镜像、外发或部署。

## 交付与约束

- M13-R01、M13-R02、R-039 由 [清洗模块](../../src/industrial_ai/knowledge/cleaning) 实现。[共享文档合同](../../src/industrial_ai/contracts/document.py) 延续 M12 的导入兼容性，DocumentIR JSON Schema 与上次归档一致。解析和清洗之间通过受权端口传递不可变修订。
- [字段规则](../../src/industrial_ai/knowledge/cleaning/normalize.py) 处理换行、边缘空白、前导 BOM 和控制符。只对有明确字面依据的日期和单位给出独立提示。负号、百分号、小数位、中文编号、版本、设备型号、代码和公式缓存按原值保留。每字段最多 16 个提示，超出时标记。敏感标识只提示复核，不能替代 M11 分级。
- [结构检查](../../src/industrial_ai/knowledge/cleaning/structure.py) 记录所有重复出处。PDF 页边候选限顶部或底部 8% 区域，位置差不超过页面相应尺寸的 0.5%，仅隐藏有正文的不同页上同边、同文且满足保护条件的后续重复项。CleanIR.body 用于去重复页边的视图，blocks 保留每个原始位置和表格。冲突比较限同表、同首列标识、同列与相同表头引用，排版清理后按字面比较。缺失、低质量和冲突候选保留原文，不填零、不判定正确值。
- [转换日志与合同](../../src/industrial_ai/knowledge/cleaning/contracts.py) 保存规则版本、变更前后定位与摘要、必要的原字段、单元格顺序、提示和重复来源。restore 可重建输入修订。反序列化时重演清洗，拒绝改写负号后重算摘要、伪造提示、隐藏正文或删除告警。转换设 15 秒协作时限，输出上限 48 MiB，最多 6 万条警告。超限或取消不登记部分结果。
- [受信装配](../../src/industrial_ai/bootstrap/knowledge.py) 使用原主体当前授权调用 `build_cleaner(engine, access, catalog).consume(event_id, checkpoint=...)`。核验 knowledge.parsed 投递、租户、项目、主体、解析版本和摘要。转换在事务外执行，登记前重新读取原版，提交时复核权限和取消。并发重投只有一份清洗修订及一条初始事件。带告警版本发送 knowledge.clean_review_required，无告警版本发送 knowledge.cleaned。
- [迁移 0013](../../migrations/versions/0013_clean_revision.py) 将 clean_revision 与确切解析修订及摘要关联，独立的 clean_review 登记处置。同一清洗版本只允许一份处置，冲突返回 409。两表均拒绝原地更新和删除。人工已阅或要求更正不会抹掉警告，也不会签署事实或批准发布。更正原件需提交新版本。

## 接口与恢复

[文档路由](../../src/industrial_ai/interfaces/knowledge.py) 统一使用受保护身份。以下路径以 `/api/v1/documents/{document_id}` 开头。普通质量查询不会执行清洗。

|操作|必需输入及授权|结果|
|---|---|---|
|GET /cleaning|version_id，当前原版读取权，支持 offset 和 limit|质量状态、字段及重复统计、警告页和抽查位置，无原文或哈希|
|GET /cleaning/changes/{index}|version_id、clean_id，序号从 1 开始，所有者及 APPROVE 权限|指定字段的清洗前后值与规则，禁止缓存|
|POST /cleaning/review|Idempotency-Key、version_id、clean_id、decision，所有者及 APPROVE 权限|acknowledge 记录已阅，request_correction 要求更正。原始异常仍可查|

[合同及实际表结构](contracts.json) 包含 CleanIR、TransformationLog、QualityReport、资料 OpenAPI 及从新建实库读回的 23 个字段、14 项约束和两个触发器。[实测记录](results.json) 包含 20 份改动路径、版本、环境、命令、退出码、耗时、输出、JUnit 摘要、覆盖率和逐例对应关系。

## 工程用例和真实轨

|唯一 Case|轨道|实测断言|状态|
|---|---|---|---|
|TC-039-POS|OFFLINE|六种格式文件、清洗前后对照、血缘、重复来源和质量报告|PASS|
|TC-039-NEG|OFFLINE|数字与单位保护、错列和合并跨度、篡改、异常日期、超限及取消|PASS|
|M13-FUNC|CONTRACT|确定性规则、清洗日志、敏感标记、重复页边与表格、缺失与冲突候选、受权处置|PASS|
|M13-EDGE|CONTRACT|跨行及合并格、公式缓存、恢复定位、多个版本、撤权、并发幂等及事务回滚|PASS|
|TC-039-HUMAN-1|HUMAN|缺 IN03 客户授权、分级、脱敏、保留条件、真实文档和人工对照|BLOCKED|

按执行图去重后工程必需 4/4。results.json 的 cases 以零起始下标关联 passed_tests 内的测试名与耗时。不同断言可复用实测用例，项目总数只计算实际执行次数。真实轨没有使用合成夹具代签。

## 环境、命令与结果

Windows 11，Python 3.14.5，PostgreSQL 16.14，Redis 5.0.14.1。身份、文档和扫描审批回执为合成数据，实际执行应用路由、私有文件、隔离解析、数据库事务、授权与消息登记。初测从 0012 升级，最终回归用全新独占回环测试库从空库升级到 0013。临时 PostgreSQL 和 Redis 已停止。

|执行组|通过|失败|跳过|耗时|退出码|
|---|---:|---:|---:|---:|---:|
|离线与既有回环切片|1867|0|0|82.08 秒|0|
|其余集成与服务验证|326|0|0|128.73 秒|0|
|合计|2193|0|0|并行运行|0|

复测需在独立测试环境激活 .venv。PYTHONPATH 包含项目根与 src，COVERAGE_RCFILE 指向 tools/ci_coveragerc，两组 COVERAGE_FILE 分别指定 coverage-final.offline、coverage-final.pg。离线组不配置数据库。集成组的 INDUSTRIAL_ENVIRONMENT 设为 test，INDUSTRIAL_DATABASE_URL 与 INDUSTRIAL_TEST_PG_URL 指向相同独占回环测试库，库名含 test，INDUSTRIAL_TEST_REDIS_URL 指向专用回环实例。重新运行时另选输出目录以保留历史证据。

```text
python -m alembic upgrade head
python -m coverage run -m pytest -o "addopts=-ra --strict-markers" tests/unit tests/security tests/contract tests/integration/kb_slice --junitxml=deliverables/wp039/final-offline.xml -q --tb=short
python -m coverage run -m pytest -o "addopts=-ra --strict-markers" tests/integration --ignore=tests/integration/kb_slice --junitxml=deliverables/wp039/final-pg.xml -q --tb=short
```

- WP-039 共 147 项，含 129 项纯合同及 18 项实库验证。复验 WP-037 的 152 项和 WP-038 的 171 项。另以 PYTHONHASHSEED 38 和 39 独立运行合成 CSV、TXT、MD，分别比对输入、解析和清洗摘要及反向恢复结果。两次完全相同，未重复计入测试总数。
- 整体行覆盖率 94.10%，分支 87.96%。清洗目录命中 517/533 行和 206/216 分支。既有授权、状态机、预算、对账和联合发布分支仍低于建议值 90%。Starlette 测试客户端弃用警告保留。
- 离线锁定和构建、Ruff、格式、Windows 与 Linux 类型目标、中文注释、架构、密钥、静态清单及四个失败夹具、历史证据、许可证、96 包 SBOM、迁移头、JUnit 与覆盖率报告核验均返回 0。没有新增依赖，Linux 仅做类型检查，未运行实时漏洞库查询或远程 CI。
- [缺陷登记](../../execution/DEFECTS.md) 中 DEF-032 至 DEF-039 对应 results.json 下的 defects 和 development，保留首次失败、失败项、整改和复测结果。修复了复合单位截断、敏感词误报、页边误隐藏、错列漏报、跨工作表表头、转换记录篡改、共享公式缓存改写和空格导致的冲突误判。共享主体测试首次缺少夹具导入，补齐后定向及全量通过。

## 仍需验证

规则和阈值为工程实现，真实文档效果待 IN03。常驻消费调度、实际企业身份和签核仍需单独接入。按用户要求跳过 Docker，STEP-048、G-S03-E 与 TC-024-E2E-1 保持阻塞。S06 尚未整体通过。下一可执行项为 STEP-079 父子切片。
