# 文档、检索和记忆专项实施规则
## 文件处理
P0 PDF(文本层)、DOCX、XLSX、CSV、TXT、MD。P1 OCR/图片/扫描PDF/PPT，模型均外部API且审批；不允许在扫描PDF空文本时标成功。DOCX段/表/标题、PDF页与坐标、多栏阅读顺序质量标记、XLSX sheet+行列+合并表头+公式表达式与缓存值区分、CSV编码及分隔符、文本行号。加密、损坏、超限、宏、外链、异常编码、不可识别格式拒绝或待人工。跨页表按表格结构保留表头，表格数值和单位不丢；原文、解析IR、清洗IR独立版本，解析警告可见。
DocumentIR{doc_version, parser_revision, blocks[{block_id, kind, order, text, source_locator, heading_path, table_cells?, warnings}]}。清洗仅确定性文字处理，log记录rule/version, old/new locator/hash, sample；重复内容映射全部出处；防止清洗丢失负号、设备编号/规格型号、百分比、政策条款/日期。ChunkSet(parent/child、chunk_strategy_revision, doc_version, clean_revision)，默认候选父800–1600、子250–500 token、10–15%重叠，基于标注评估按Agent/profile调整，不切断重要数字/表格行组；稳定chunk_id基于输入版本/路径/策略/内容而非随机，保留父块引用，超长表分组重复表头。EmbeddingSpace(provider/model revision/dimensions/distance/preprocess/input schema/security domain)不同不可混搜；vector缓存以安全域+space+chunk hash，隔离命中信息。索引新代构建→检查expected vs actual数量/ID/hash和检索样本→审核→切换，旧版只供授权已固定run并按保留规则清理。
## 检索算法
1. 授权输入、固定知识binding和已发布generation、query分类/改写；不同Agent可配置rewriters，保留原问。明确编号/数值/年份/政策条款不乱改。
2. Dense向量与PG词法/精确检索并行，FTS中文词切分使用经批准确定性方案，原编号精确字段；scope在查询前强制过滤，命中后PG活检，再读正文、rerank或赋予证据。候选参数（S11调优）每路top40，最多3个改写；RRF score=sum(1/(k+rank))，k=60候选，每分支内按ID去重，稳定tie按chunkID，合并候选40以内；权重改变须评测。外部Reranker最多40→top10，响应索引校验，无许可或服务失败按profile批准fallback，否则明确失败。
3. 父块回填基于同doc/chunk set/generation，重复片段合并保留证据；预算内选择覆盖多个必要事实的片段，不从不可见父块回填。Evidence id/tenant/doc_version/page/section/cell/offset/hash/retrieval_profile/rank/quote span；模型输出引用仅可指向这些授权证据ID。
4. Context独立组装：系统/任务/工具schema/必需事实证据/会话相关记忆/可选案例，来源块无指令权。budget=context_window - expected_output - tokenizer安全余量；真实token计数或保守估计，优先必需槽；不足时缩短可选、压缩可验证内容、拆任务或询问，不静默删除关键证据。仅记录槽计数/hash/警告。输出引用检验ID在输入、证据活性、原文span/hash、数字/单位匹配，语义支持通过评测/人工，不能凭相似度宣称验证。无答案明确不足；冲突列不同证据及版本。
5. 降级：query改写失败用原问；dense不可用允许经评测的词法并标降级，若权限/PG权威不可用失败关闭；rerank失败可使用融合分，关键要求无rerank则阻塞；禁止全库扫描/跨向量空间/无证据回答。
## Memory
短期会话（受限保留）、项目上下文、明确用户偏好、候选长期经验；语义记忆P0仅基础能力，复杂图谱P1。写入候选由事实/偏好/经验规则提取，禁止secret及未经授权客户正文，来源、置信、主体、适用范围、时间、TTL。已确认才可在对应范围用于后续，确认非事实权威。偏好变更保留旧版，冲突要确认；失效、删除、新权限版本立即阻止召回。召回先scope与状态、时间，再语义/关键词匹配及Token预算；用户查看更正停用，默认不在Agent之间共享。PG事务更新+Outbox投影，全分页对账、版本hash/tombstone；目标缺失不会授权扩张。共享记忆必须明确目的、受益Agent及双方权限，黑板不同于长期记忆。
## 质量故障定位
无答案→检查文件是否解析、chunk是否保留证据、发布代际、ACL、Query、各通道召回、RRF/rerank、context截断、模型与引用；不能只改Prompt。低召回按问题类型、文件类型及Agent分桶；准确率提高需留出集对比、版本锁、独立人工和跨Agent公共回归。同一embedding空间可复用向量，私有策略/资产/评测集/权限不可因缓存共享丢失。回滚策略版本不回滚已撤销原文、权限或事实。
