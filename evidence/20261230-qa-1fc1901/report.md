# 结构化问答截断与分支集成复测

2026-12-30 在 Windows、Python 3.14.5 和 uv 0.11.20 下复测提交 `1fc1901`。使用合成授权、离线 HTTP 响应和专用临时目录。各次运行的提交、参数、退出码、输出摘要与日志指纹见 [results.json](results.json)。从 `python/` 运行，复现时将 `$RUN_DIR` 指向新的本地测试目录。

## 发现与修复

| 编号 | 原始结果 | 改动及复测 |
|---|---|---|
| DEF-CI-003 | `bed1907` 的上下文装配导入顺序触发 Ruff I001 | `553b76d` 只调整两行顺序。复跑 lint 和 395 个文件的格式检查通过。 |
| DEF-CI-004 | STEP-032、034 重开后，原校验器在 STEP-035 发现无效前置 | `50e2868` 重开依赖的 10 个步骤，另将受运行入口变更影响的 B12-E2E 设为 NOT_RUN。4 组负例通过，36 份归档核验通过。 |
| DEF-061 | 供应商报告长度截断时，合法 JSON 仍会交付，未闭合的 JSON 则在结算前报错。加入回归后 6 项失败、1 项通过。 | `1fc1901` 在解析前识别截断。7 项边界测试通过。两组问答、网关测试合计 30 项通过。 |

用 `uv run --no-sync pytest -q tests/unit/test_wp016_verify_gateway.py tests/contract/test_wp022_execution.py` 复核。新增用例覆盖截断的完整、残缺和空正文，缺少一项或全部用量，以及正常结束。用量明确时只结算一次。费用不明时保留预占且不重试。运行入口只允许完整回答进入引用核验，截断时保留回执并拒答。

## 选型与边界

核对 [openai-python 2.14.0 的解析顺序](https://github.com/openai/openai-python/blob/v2.14.0/src/openai/lib/_parsing/_completions.py#L99-L100)、[截断用例](https://github.com/openai/openai-python/blob/v2.14.0/tests/lib/chat/test_completions.py#L528)、[版本记录](https://github.com/openai/openai-python/blob/v2.14.0/CHANGELOG.md)和 [PyPI 包元数据](https://pypi.org/project/openai/2.14.0/)。该版使用 Apache-2.0，声明 Python ≥3.9。其异常接口不负责本项目的 M02 预占和结算。沿用现有 M03、HTTPX 和 Pydantic，独立实现截断判断，未安装 SDK、增加依赖或修改迁移。

Windows 组 2,258 项通过，零跳过。Starlette 对现有 HTTPX 测试客户端给出一条弃用警告。锁、类型、注释、架构、密钥检查和 wheel 构建通过。容器集成、供应链和联合覆盖率由 PR 工作流独立报告。本次仅核实上述回归，未执行真实模型评测、客户数据处理或部署。WP-016、022、045、046 的工程和正式验收仍以台账为准。
