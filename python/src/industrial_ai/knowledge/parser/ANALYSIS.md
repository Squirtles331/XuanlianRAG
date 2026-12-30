# STEP-123 已发布资料分析

M11 完成上传、扫描、M12 解析和发布后，M06/M09 通过授权任务选取精确版本和 M16 证据。仅从权威端口读取这些已提交结果。受信装配使用以下映射。

- `Analysis.published(run_id)` 复核租户、主体、运行、发布状态、输出摘要、原始资料和证据读权，返回 Source 与 DocumentIR。`overview` 只展示文档定位、样本、表格和警告。
- `selected(source,index)` 复核不可变输出序号，返回 M22 Claim、模型所选编号和 M16 已登记的 M22 Evidence 字典。模型不能自行生成坐标或授权。对比、画像由多个语义字段组成，来源不足保留待补或有依据的 unknown。M22 检查同键冲突。
- `candidate` 按单条命令调用 M22 `FactCandidate.extract` 与 `FactService.propose`。M09 按运行、序号和输出摘要分配稳定命令键，重试不得重新分配。人工修正按新证据重新提名。`review` 必须核对 linked，委派给 `FactService.decide` 处理真实签核、确认、拒绝或撤销。
- `analysis_nodes(Registration,reviewed,retrieve,parse,extract)` 为 M07 绑定 N06、N07、N08。必须由受控适配器检查固定版本、M09 权限与预算。未装配时保持禁用。

2026-12-30 对照 [unstructured 0.18.21 文档元素](https://github.com/Unstructured-IO/unstructured/blob/0.18.21/unstructured/documents/elements.py)，已有 DocumentIR 提供稳定位置、表格和受限解析，无需新增解析器与可选推理依赖。离线用例已核验原件版本和项目隔离。实际资料、模型、批准的字典与人工授权仍需独立验证。
