# S06 知识链前置复审与回归

2026-12-30 · V3.0 · WP-037 至 WP-040 · 研发与复核 Codex 知识组，隔离 PostgreSQL 由主智能体执行

## 本轮边界与结论

基线 `f468f8b`。代码和合成数据版本 `ea5a48b782a32d38eaee614707390f049a7ce7ed`。STEP-073 的工程前置 026、028、018、022 在本地正式台账均为 ENGINEERING_PASS。依据本轮实际执行结果建议按 STEP-073 至 080 顺序恢复工程结论。正式状态由主智能体依次登记并重核前置。独立复测结果不自动改变台账。

|工作包|工程 Case 达到检查点|离线、合同、安全 pytest|真实本机集成 pytest|真实业务轨|
|---|---:|---:|---:|---|
|037|6/6|129|32|无独立 HUMAN Case|
|038|6/6|149|22|TC-038-HUMAN-2 BLOCKED|
|039|4/4|129|18|TC-039-HUMAN-1 BLOCKED|
|040|4/4|84|13|TC-040-HUMAN-1 BLOCKED|

合计 491 项离线及 85 项本机集成通过，零失败、零跳过。每项 pytest 只计一次。三项 HUMAN 均缺 IN03 及真实人工评判记录。未进行 Docker、S3、Qdrant、收费模型、真实资料抽检、企业审批和生产联调。没有镜像摘要或正式发布清单。此次沿用 WP-037 已有本机验证范围，使用真实 PG、私有文件存储和本机 HTTP，扫描、索引、审批凭据为人工构造的虚构测试输入。没有用合成凭据证明外部服务或签核真实有效。

- [离线及静态检查命令、环境、时间、退出码与 SHA-256](20261230-210745-693/run.json)。工作目录为当前树 python/，PYTHONPATH 指向该树 python/src，解释器来自项目虚拟环境。Ruff、格式、中文注释、架构和 mypy 均退出 0，未改锁文件。存在 TestClient 使用 httpx 的弃用警告。
- [集成命令](20261230-210734-111/environment.txt)、[迁移至 0017](20261230-210734-111/upgrade.txt)、[集成汇总](20261230-210734-111/pgtest.txt)、[逐测试结果](20261230-210734-111/pgtest.xml)、[原件与脱敏副本摘要](20261230-210734-111/digests.json)。原始输出位于工作区 deliverables/python-recovery/catalog/20261230-210734-111。副本去掉主机名和绝对路径并统一换行。复现时将测试库连接环境变量指向独占本机 PG，在 python/ 运行 `python -m alembic upgrade head`，按命令记录将 `-o "addopts=-ra --strict-markers"` 的赋值作为一个参数。
- 改动范围包括 python/src/industrial_ai/knowledge/catalog/service.py 和 python/tests/integration/test_wp037_catalog.py。M11、M12、M13、M14 分别沿用 0011、0012、0013、0014，重审时纳入 0015 的代际切换约束及 0016 的墓碑，不新增迁移或依赖。2026-12-30 查阅 [SQLAlchemy 发布记录](https://github.com/sqlalchemy/sqlalchemy/releases)、[2.0.44 查询与锁实现](https://github.com/sqlalchemy/sqlalchemy/blob/rel_2_0_44/lib/sqlalchemy/sql/selectable.py) 和 [PostgreSQL 方言测试](https://github.com/sqlalchemy/sqlalchemy/blob/rel_2_0_44/test/dialect/postgresql/test_compiler.py)。SQL 行锁不能阻挡插入另一条更高修订的 ACL，沿用项目锁定 SQLAlchemy、PgAccess 和事务读取，补查当前授权。M14 补测使用标准库 [CPython 3.14.5 dataclasses](https://github.com/python/cpython/blob/v3.14.5/Lib/dataclasses.py) 与[相关测试](https://github.com/python/cpython/blob/v3.14.5/Lib/test/test_dataclasses/__init__.py) 的 replace，独立替换不可变证据的单一字段。

## DEF-068 整改

源码复核发现借用外层事务的 retrieval_version 返回时仅复核代际，缺少在耗时端口后再查项目和文档授权的步骤。第二个连接可在原有行锁之外新增权限版本。旧式首发 publish 路径没有在提交前再次核对签核。修订后在同一事务重新检查当前作用域、ACL、原件版本与审批，外部索引首发和显式代际切换均在写入事件后、提交前复验。失败撤回状态、命令和事件。没有把源码复核记录为修复前实跑失败。复测可在上面的 JUnit 中定位四项 test_retrieval_blocks_new_policy_during_generation_check、两项 test_publication_rechecks_approval_before_commit、单项 test_reindex_does_not_cross_agent_or_accept_unbound_switch，七项通过。

## 工程 Case 逐项映射

表中函数均可在同包输出或上方集成 JUnit 中按名称片段查到。每包离线结果包含参数化子用例，列出关键断言便于复核。

### STEP-073、074 目录与上传

[WP-037 执行明细](20261230-210745-693/wp037.txt) 包括 test_wp037_policy、blobs、scanning、http。本机集成文件为 test_wp037_catalog。

|Case|证据及检查结果|
|---|---|
|TC-037-POS|positive_release_and_pinned_link 与 allowed_inputs 通过，绑定真实原件身份、分类、代际和批准。|
|TC-037-NEG|negative_read_states、negative_unverified_or_missing_proofs 与 different_original_never_reuses_receipts 拒绝隔离原件、未核验索引、不同原件和缺失批准。|
|TC-037-SECURITY-1|unsafe_names、unsafe_office_parts、archive_header_integrity、symlink_and_corruption、resource_limits、跨租户同名与 PG ACL 撤权负例通过。|
|TC-037-INTEGRATION-2|quarantine_missing_and_wrong_receipts、index_generation_is_verified_and_live、controlled_api_submission_scan_publication_and_removal、orphan_after_real_rollback、DEF-068 七项均通过。PG 与私有原件共同验证隔离、损坏、投递回滚和禁用。|
|M11-FUNC|space_scopes_and_project_binding 五类空间、private_knowledge_share、optimistic_versions、immutable_blob_hash、retention_blocks、HTTP OpenAPI 与代际切换通过。|
|M11-EDGE|cross_tenant_same_filename、failed_new_version_keeps_old、latest_only_admin、retired_agent_and_wrong_project、policy_revision_changes、DEF-068 验证不同租户的独立引用、私有空间、旧版、残留索引和撤权。|

### STEP-075、076 六格式解析

[WP-038 执行明细](20261230-210745-693/wp038.txt) 包括 office、pdf、text、boundary。集成为 test_wp038_parser 与 test_wp038_b03。

|Case|证据及检查结果|
|---|---|
|TC-038-POS|docx_headings_lists、xlsx_tables_formulas、columns_and_continuation、csv_physical_field、txt_heading_path、md_headings 覆盖六格式字面、页码、坐标、表头与标题顺序。|
|TC-038-NEG|real_isolated_input_rejections、never_returns_empty_or_unsafe_result、garbled_or_empty、invalid_spreadsheets 和 text_resource_limits 覆盖损坏、扫描件、加密、超限、公式缓存及空成功拒绝。|
|TC-038-INTEGRATION-1|six_formats_from_scanned_event_to_ir、parse_failures_never_create_results、late_fence_failure、concurrent_redelivery、approval_revoked_while_reading_result 通过，真实子进程、PG 事务与投递校验。|
|M12-FUNC|word_styles、sheet_zero_cache、csv_directive、md_setext、partial_scan_preserves、limits_and_sampling 保留格式专有定位和警告。未接入 P1 OCR。|
|M12-EDGE|separate_tables_and_merged_cells、columns_and_continuation、bounded_content_streams、position_integrity_after_transport、table_anchors、office_corruption_and_unsafe_links 验证中文分栏、跨页合并、坏包及篡改定位。|
|B03-E2E|三项 test_b03_ 使用真实回环 HTTP、合成授权、临时文件、PG 与解析子进程，验证项目和个人空间、版本追加、进度、发布及移除、异常请求、撤销及不可部分泄露。|

### STEP-077、078 清洗

[WP-039 执行明细](20261230-210745-693/wp039.txt) 包括 normalize、structure、transform，PG 文件为 test_wp039_cleaning。

|Case|证据及检查结果|
|---|---|
|TC-039-POS|parse_clean_restore_by_format、quality_report_is_auditable、normalization_preserves_evidence、field_comparison 和 quality_review 确认转换可追溯，复核者必须有权。|
|TC-039-NEG|no_margin_suppression_of_quantities_and_terms、quantity_aliases、reject_broken_log、conflicting_review_commands 保护负值、百分比、编号、页边和复核并发。|
|M13-FUNC|repeated_margins、table_shape_links_and_values、hints_do_not_replace、missing_and_low_quality、conflict_scope、duplicate_delivery 验证原值、敏感提示、规则摘要、重复出处和异常处置。|
|M13-EDGE|merged_ranges、continuation_is_not_a_duplicate、cells_cache_and_locations_survive_pg_roundtrip、restore_by_format 验证合并单元格、跨行定位、编号、单位、版本隔离与确定性。|

### STEP-079、080 父子切片

[WP-040 执行明细](20261230-210745-693/wp040.txt) 包括 sets、tables、text，PG 文件为 test_wp040_chunking。当前默认策略 m14.1 边界版 2，按 UTF-8 字节保守计量，父 1200、子 400、重叠 12%。

|Case|证据及检查结果|
|---|---|
|TC-040-POS|parse_clean_chunk_by_format、title_path_code_and_clause_boundaries、long_continuous_text_exact_count_and_overlap、chain_links_each_chunk 验证分层、计量及真实定位。|
|TC-040-NEG|oversize_and_hard_limit、empty_projection、invalid_serialized_set、reidentified_child、cancellation_or_revocation、duplicate_delivery 验证异常不成功、受控溢出、取消及重复。|
|M14-FUNC|page_local_headers_and_inherited_units、merged_rows_crossing_soft_limit、literal_survives_candidate_cuts、trimmed_repeated_text、strategy_changes 定位完整、保留表头及单位、同输入稳定。|
|M14-EDGE|pdf_word_and_excel_keep_original_references、hidden_margins、recheck_source、immutable_relational_links、identical_bytes_never_share、missing_original_blocks 验证跨版本隔离、同集父子外键和原件缺失阻断。|

前置恢复后需由 M15 独立完成真实索引、双向分页及删除验证。上面的合成代际凭据只覆盖 M11 端口行为。

补充提交 `fafc2fe` 的 test_tc040_read_evidence_checks_every_child_and_parent 由主智能体在组合工作树验证，单独核查父块授权冲突、命中次序、错版本与错摘要。该新增测试不计入以上 `ea5a48b` 的 85 项结果。
