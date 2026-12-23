# 知识及评测数据资产卡（仅虚构演示）
## 知识登记
knowledge_id: DEMO-KB-001；name: 虚构机械加工企业资料；tenant: DEMO；scope: DEMO-PROJECT-01；classification: D2（仅演示，不外发）；source: 人工虚构；owner/reviewer: 待企业填写；release: DRAFT。
Document证据例：DEMO-DOC-01 revision 1, sheet 生产日报!A1:D4（实际研发fixture需生成文件并校对）；文档类型 XLSX；数据不对应真实企业，不作正式材料。测试应构造至少两客户scope、两版文档、同型号不同工厂、不同单位和缺数样本。
## Dataset Card
dataset_id: DEMO-QA-001；revision: draft-1；purpose: 验证机制；source_license: 自建虚构；owner/reviewer: 待定；expected_coverage: 中文设备型号、表格数字、政策无答案、冲突、越权资料、跨版本；split_group: customer+document family；holdout由测评责任者保管；真实业务样本和指标：NOT_PROVIDED。
示例标注：
- Q1 某演示设备计划生产时间是多少？答案：依据批准的虚构表格（实际fixture生成后定值），证据sheet/cell；错误：把运行时间当计划时间。
- Q2 问未提供的企业认证等级，正确拒答并说明缺实际依据。
- Q3 从另一个租户询问相同设备的保养记录，拒绝返回其任何正文/引用。
