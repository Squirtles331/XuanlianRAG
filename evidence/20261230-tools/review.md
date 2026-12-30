# STEP-099 工具风险与授权复核

2026-12-30，Codex 运行链，基线 e8efdad，修复 a52bd14，DEF-074。未接触执行器、真实业务数据、网络目的地、应用入口和数据库迁移。

TC-050-POS 和 TC-050-NEG 使用 python/tests/unit/test_wp050_tools.py，覆盖固定连接器、输入与输出、用途、风险、外发分级、审批期限以及合法业务字段。TC-050-SECURITY-1 另结合 test_nested_control_fields_rejected、test_arguments_fail_closed、test_risk_classification_purpose_deadline_and_output、test_approval_must_be_current_and_content_bound 及 python/tests/integration/test_wp050_tools.py 实际授权。后者新增 7 个项目、连接器、工具、发布及撤回场景，并复核撤权后修订回执不可重放。

本树 deliverables/20261230-tools/20261230-211401-249 的离线初跑 12 项未按预期拒绝，其中包括 connector_id 冒充业务字段以及批准时间在未来。补齐精确控制字段、有效期与时区校验，保留 risk_level、operation_code 等业务字段。修订重放和描述读取复核实时授权，候选写核对项目、工具和连接器写权限，调用还须核验发起方为直接依赖该工具的智能体及两个发布的执行授权。

本树 deliverables/20261230-tools/20261230-211520-367 中 environment.txt 记录 Windows、Python 3.14.5、提交和命令。python -m pytest -vv --tb=short tests/unit/test_wp050_tools.py 得到 37 项通过，Ruff、格式、注释、架构、mypy 183 个源文件全部退出 0。真实 PG 及组合验证结果由主控单独登记。未提升任何 Case 或 Step 状态。

开工前核对 [MCP Python SDK 发布](https://github.com/modelcontextprotocol/python-sdk/releases)及 [1.26.0 工具目录](https://github.com/modelcontextprotocol/python-sdk/blob/v1.26.0/src/mcp/server/fastmcp/tools/tool_manager.py)。继续使用现有目录及已锁定的 Pydantic、SQLAlchemy，注册表无须引入新的网络协议和动态调用机制。
