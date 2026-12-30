# Python 开发交接（2026-12-30）

## 最新进展 · Python 代码已合并，工程准入仍按执行图处理

按用户要求将 rehearsal/python-ready6 的 2ac58ad 合入 python 的 1d34c5e。合并前逐文件核对暂存树，`python/` 的 Git 树为 `146e079d3aedd859145fefa6568abca0ba1c2b63`，与[候选实测](../evidence/20261230-links/shutdown-retest.json)版本相同。原分支的四条新增缺陷登记和全部测试证据保留。32 个功能分支的实现已汇总，后续从 python 继续开发，不要重复应用历史候选提交。

代码归并不改变工程、外部验证或签核结论。[逐项清单](../evidence/20261230-links/queue.json)中的前置和 [STEP-048、082 阻塞说明](../evidence/20261230-links/report.md)仍有效。复验使用当前合并版本，运行 `python tools/validate_starter.py --self-test`、`python tools/check_evidence.py` 后按执行图补齐工程用例。正式应用启动继续按 [基础装配说明](../python/src/industrial_ai/bootstrap/BASIC.md) 显式提供已授权的业务端口。

## 合并前记录 · 基础业务贯通与连接回收

完整组合已推送至 rehearsal/python-ready6 的 2ac58ad。正式 python 保留原有集成范围，补入测试引擎回收 9481b65 和 API 关闭回收 63b4176。参见[报告](../evidence/20261230-links/report.md)、[逐项前置和提交](../evidence/20261230-links/queue.json)、[远程初测与本机失败](../evidence/20261230-links/ci-retest.json)、[最终 3462 项回归](../evidence/20261230-links/shutdown-retest.json)和[清理记录](../evidence/20261230-links/cleanup.json)。两项资源回收用例在本轮 55 项业务用例之外新增。

恢复先执行 `python tools/validate_starter.py --self-test` 和 `python tools/check_evidence.py`。公共启动与关闭流程需按当前代码版本核对 PG、API 和订阅恢复。待 STEP-048 容器端到端、STEP-082 容器索引和获批 Embedding 分别满足后，再按清单独立复验知识和流程两线。共用 e1f0011 和 766f975，避免重复应用。暂不推进 26 项正式状态，保留 DEF-063-KB、DEF-072-KB 联验，未对外调用模型或进行业务签核。

以下为历史交接。

## 基础工作台与 26 项组合复验

正式分支仅登记复验和缺陷证据，代码仍为 c8577e7 对应树。受信入口、工作流编辑器、协同恢复、材料预览、历史与反馈的组合装配在 rehearsal/python-ready4 的 2657b70。见[复现和入口说明](../evidence/20261230-basic/report.md)、[逐步候选和直接前置](../evidence/20261230-basic/queue.json)、[最终实测](../evidence/20261230-basic/results.json)、[失败复测](../evidence/20261230-basic/failures.json)及[清理凭据](../evidence/20261230-basic/cleanup.json)。最终 2855 离线与 550 集成测试通过，较 55844f1 净增 59 项。专项和中间结果不再累计。

恢复先运行 `python tools/validate_starter.py --self-test`，评估 4b7e1dc 的 M04/M09 暂停处理及 WP-018 至 020 下游证据影响。这个公共补丁位于两个分支分叉前，只取一次。正式 STEP-048 等待容器端到端验证，再按前置评估 rehearsal/python-flow4 的 5b056b5。STEP-082 等容器 Qdrant 加授权 Embedding，复验 083 起的知识链后才能按图评估 rehearsal/python-knowledge4 的 1b46a39。两路条件满足后再按图逐个核对 119、125、127、129、131。不可将 26 个顺序提交直接整批合入。工作台场景、正式签核和业务运行须装配真实受信端口，未验收真实服务。

下文保留此前交接。

## 双路径独立装配与增量回归

正式 Python 代码仍为 c8577e7，本轮仅登记隔离分支证据，未改工程状态。基线 a466a56。D 盘已清理 103 个已停机的临时测试库和 659 个缓存目录，核验 1278 份相邻证据哈希一致。新增或加严 26 项基础功能的测试，完整候选 55844f1 实测 3346 项通过，较 4f8a767 净增 113 项。见[复验及恢复命令](../evidence/20261230-dual-path/report.md)、[26 步提交和分路测试](../evidence/20261230-dual-path/queue.json)、[完整实测](../evidence/20261230-dual-path/results.json)与[初测失败](../evidence/20261230-dual-path/failures.json)。

当前正式前置仍为 048、082。先执行 `python tools/validate_starter.py --self-test`。048 双智能体容器验证通过后按图从 049 开始，独立分支 rehearsal/python-flow2 停在 d268b79。082 需要容器 Qdrant 与授权 Embedding，随后还需复验 083 起的知识链。095 前置满足后可从 rehearsal/python-knowledge2 的 9a38d9a 按步骤取用。两者都具备条件后，再核对 rehearsal/python-ready2 后续 5 项的逐项前置。候选的两个父版本已调整，原 4f8a767 单链历史只供追溯。正式已发布迁移未改。不得用旧演练库直接升级或用分支回归替代工程门禁。

以下交接记录保留历史版本和命令。

## 分支兼容复核与发布死锁修复

本地 python 代码基线 c8577e7 已修复 DEF-080，2447 项离线和 439 项集成测试通过。工作流、知识应用、事实与材料在独立树并行修复，rehearsal/python-ordered 的 4f8a767 已按依赖拆为 26 个提交，共 3233 项通过。两套结果有重叠。本轮增加 53 项跨包和 2 项并发测试。参见[完整报告和复现说明](../evidence/20261230-compatibility/report.md)、[失败记录](../evidence/20261230-compatibility/failures.json)、[分支与逐步验证](../evidence/20261230-compatibility/queue.json)和[修复后的组合测试](../evidence/20261230-compatibility/ordered.json)。

当前可执行的正式前置仍为 STEP-048 和 082。分别需容器端到端和容器 Qdrant 加获批 Embedding，本轮按要求跳过。未将 26 项代码和 14 个候选迁移接入 python。恢复时先运行 `python tools/validate_starter.py --self-test`，再按下方交接恢复两条验证链。每步按当时台账、实际迁移头、完整依赖和授权复核。不要直接整批合入演练分支。下文为历史交接。

## 26 个独立分支补充回归

在 `c1c19ee` 之后复核余下的 26 个功能分支。每个分支均有自己的提交和实测，合计 241 项离线、53 项本机 PG 测试通过，较对应基线净增 154 项。详见[逐包修复和集成注意事项](../evidence/20261230-independent-26/report.md)、[分支提交和测试明细](../evidence/20261230-independent-26/results.json)及[初次失败记录](../evidence/20261230-independent-26/failures.json)。其中 127 最初因测试夹具未提供提纲端口失败，补足夹具后确认三个真实反例。129 的注释检查初次缺少工具目录，恢复本树工具目录后已通过。

正式工程前置仍受 STEP-048 和 082 限制。本轮只在本地 python 分支登记交接资料，未合入这 26 项代码，原执行图与台账不变。下方 2884 项是集成候选的历史回归，不能与本轮分支测试相加。后续集成请按报告中的提交及文件范围核对上游差异，尤其注意 107 的消费者矩阵、115/117 与 119 的重叠代码和 121 至 131 的历史依赖。

## 本地集成候选 6bfe387 的工程复验

[组合回归报告](../evidence/20261230-recovery-delivery/report.md)和[完整命令、用例及输出摘要](../evidence/20261230-recovery-delivery/results.json)是本次测试依据。正式状态见 [LEDGER](LEDGER.json)。Windows 上 2884 项通过，其中离线 2446 项，独占服务集成 438 项。对比 python@95b6873 新增 287 项。未取得企业真实验收、签核或发布授权。

- 原重开的十个前置已复审。STEP-031 至 046、073 至 080 和 S02 工程门禁复验通过。STEP-047、081 实施审查通过，048、082 仅部分用例完成。STEP-093、099、097、101、103、105 已按各自前置接入本地 Python，紧随的工程验证通过。必须由组合根注入可信身份、专业审核、连接器及预算端口。
- 32 项余 26 项保持独立。只受 048 路径阻塞的为 049 至 071 的 12 项奇数步骤。只受 082 路径阻塞的为 095、107、109、111、113、115、117、121、123。两条路径都依赖的为 119、125、127、129、131。原分支及用例见[隔离工作清单](../evidence/20261230-python-parallel/report.md)。后续逐项核对迁移前驱和最新授权，不能整批合并。
- 允许使用容器后先执行 TC-024-E2E-1 的双智能体、慢任务取消、重启与幂等验证。048 通过后从 049 开始，依赖逐项复查。另一路需容器 Qdrant 与获批 Embedding 才能执行 TC-041-INTEGRATION-1。082 通过后先复验 083、084 以及检索、回填和 Context，满足 090 等前置再接入 095。当前不能以回环或离线模拟顶替上述两项。
- 从本树根运行 `python tools/validate_starter.py --self-test`。在本树 python 目录和锁定依赖下把 PYTHONPATH 指向本树 src，执行 `python -m pytest -q`。集成复跑必须使用独占空库及回环 Redis，按报告命令拆分环境。测试涉及写入、撤销和空库降级，禁止对共享环境直接运行。IN02、IN03、IN04 至 IN07 等真实输入继续按台账等待。评测、部署、灾备和正式准入维持原计划。

以下为先前版本交接，仅用于追溯。

## Python 并行预开发与本机复测

从本地 `python@95b6873` 建立 32 个功能工作树和 `fix/python-prerequisites` 修复树。见[分支、测试与迁移交接](../evidence/20261230-python-parallel/report.md)及[命令、版本和日志摘要](../evidence/20261230-python-parallel/results.json)。功能分支的独立开发不改变正式图、台账或原有验收记录。不要把历史分支的测试结果用于更新后版本。

- 本轮 `8edc438` 修改 M03 模型结构化响应边界和 M17/M09 提交前来源复核。此前 STEP-031/032、043–048、089–092 的关联证据不能直接证明这些修改正确，其他传递依赖按图复核。先恢复 STEP-031、073 的工程审查，分开执行 032、074 及后继复验。保持原来的十个重开步骤和 STEP-048 容器阻塞。
- 测试已恢复。复现从对应工作树的 `python/` 目录开始，将 PYTHONPATH 指向本树 src。使用专用本地 PG 测试库和合成数据，按结果清单运行迁移与 pytest。WP-018、021 队列使用独占 Redis。旧分支的多个 Alembic 头必须在准入后统一迁移，不能逐树直接升级共享库。
- 下一轮按依赖接合 M04 受权发布、M09 任务与回执、M01 权限及候选存储，先复核记忆、技能、工具与工作流定义的接口。评测 STEP-133–143 等待工程前置和授权环境，部署、灾备 STEP-145–148 和真实准入继续保留。没有外部签核、Docker、付费调用或生产操作。

## 合并主线后的复测与接续

- `c61ede5` 合入 `400287a`，保留索引和检索的历史证据。`553b76d` 修正导入顺序，`50e2868` 纠正失效前置，`1fc1901` 修复结构化问答截断。Windows 组 2,258 项通过，零跳过。见[复现命令和范围](../evidence/20261230-qa-1fc1901/report.md)及[结果](../evidence/20261230-qa-1fc1901/results.json)。
- 从 STEP-031 重审、032 复验开始。依次恢复 033、034 与依赖的 035–042、045、046，按执行图核对其他前置。知识链可独立重审 STEP-073。此前各节的结果和恢复顺序对应各自版本。
- B12-E2E 旧证据未覆盖任务上下文、摘要和提交检查变更。仅在专用测试库准备好后，从 `python/` 运行 `uv run --locked pytest -o "addopts=-ra --strict-markers" tests/integration/test_wp024_agent_runs.py` 并按实际用例复核。STEP-048 的既有阻塞及 IN01、IN02、IN03、IN08 未解除。STEP-089、091 尚未验收。

## STEP-091 引用核验与问答已实施，尚未验收

- 本地 `python` 分支从 `a2e2f94` 到 `30f2a4c`。Windows PowerShell 下对本步 13 个源文件执行 `python/.venv/Scripts/ruff.exe format --config python/pyproject.toml`，在独立工作树对本步文件执行 `git add`、`git commit`，均退出 0。按用户要求不运行测试、门禁、Docker、数据库和外部模型。未新增依赖、迁移或验收证据。
- 见[接入说明](../python/README.md#引用核验与会话问答)。发布与任务使用相同的 [answer_schema()](../python/src/industrial_ai/contracts/qa.py)。装配本轮授权检索、原文目录和批准的模型。按断言核实本批证据号、字面、数字和常用单位，再从原版映射到页、行或单元格。仅交付用过的引文，语义支持待确认。无命中跳过回答模型。会话复用 M09 任务和检查点，历史分页需绑定受控输入输出读取及 [HistoryReader](../python/src/industrial_ai/bootstrap/qa_history.py) 的实时授权，未配置时拒绝读取。
- 2026-12-30 补查 [LlamaIndex v0.14.26 发布](https://github.com/run-llama/llama_index/releases/tag/v0.14.26)、[引用节点生成](https://github.com/run-llama/llama_index/blob/v0.14.26/llama-index-core/llama_index/core/query_engine/citation_query_engine.py#L302)和[来源编号用例](https://github.com/run-llama/llama_index/blob/main/llama-index-core/tests/query_engine/test_citation_query_engine.py)。[llama-index-core](https://github.com/run-llama/llama_index/blob/v0.14.26/llama-index-core/pyproject.toml) 声明 MIT 和 Python >=3.11,<4.0。该接口重切正文并重新编号，无法直接保留项目的父子片身份、原文映射和逐版本审批。沿用已锁定的 Pydantic 2.14.4、标准库及 M11 至 M17 已有端口。仅查阅源码，未试装或执行用例。
- [DEF-058 至 DEF-060](DEFECTS.md) 来自源码审阅，均待复测。WP-022、WP-045 工程前置尚未通过。接口、会话日志、结果结构和提交检查变更影响已重开的 TC-022-POS、NEG、CONTRACT-1，TC-024-POS、NEG 及 M06-FUNC、EDGE。旧证据不覆盖本次提交。TC-046-POS、NEG、SECURITY-2 和 M16、M17 的 FUNC、EDGE 仍为 NOT_RUN，TC-046-MODEL-1 缺 IN02、IN03、IN08 为 BLOCKED。STEP-092 未启动，G-S07-E 未运行。
- 恢复验证时从 STEP-031 重审，先按下节恢复前置。在 `python/` 可用 `uv run --locked pytest tests/contract/test_wp022_execution.py tests/integration/test_wp024_agent_runs.py` 复核既有运行入口。完成 STEP-090 后，STEP-092 还需补齐本步用例，覆盖伪造编号、重复引文、单位截断、冲突与拒答、撤权、提交竞态、跨租户和历史分页。真实评测须另获授权。

## STEP-089 Context 槽位与预算已实施，尚未验收

- 本地 `python` 分支从 `9848602` 到 `ce50502`。Windows PowerShell 下对本次十二个 Python 源文件执行 `python/.venv/Scripts/ruff.exe format --config python/pyproject.toml`，在独立工作树中对本步文件执行 `git add`、`git commit`，均退出 0。未带入其他分支的改动。按用户要求不运行测试、校验门禁、Docker、数据库和外部模型，无新增验收证据。未改依赖、迁移或部署。
- [接入说明](../python/README.md#context-槽位与预算)与[装配器](../python/src/industrial_ai/bootstrap/context.py)说明工作进程如何绑定任务、检索快照、已发布指令、工具结构、模型和逐对象批准。按 UTF-8 字节保守计量，整条选择，保留必需事实、冲突版本、引用摘要和定位。只交付完整单批。拆分需 M09 单独调度，费用预检不扣款。实际启用还需提供权威来源读取、批准和租约检查端口。输出引用真实性及语义支持留待 STEP-091。
- [DEF-055 至 DEF-057](DEFECTS.md) 均来自源码审阅，待复测。M03 对话路由和目标核验变更，重开 TC-016-POS、NEG、SECURITY-2 和 M03-FUNC、EDGE，G-S02-E 待重新聚合。M06 请求封装、绑定与 M09 输入核验变更，重开 TC-022-POS、NEG、CONTRACT-1、TC-024-POS、NEG 和 M06-FUNC、EDGE，G-S03-E 仍阻塞。原证据仅适用于原提交。M16 交付及回读变更纳入尚未完成的 STEP-086、088。STEP-088 未通过，STEP-089 仅记 IMPLEMENTED。STEP-090 未启动，TC-045-POS、NEG 和 M17-FUNC、EDGE 为 NOT_RUN，TC-045-MODEL-1 缺 IN02 及逐对象批准、限额为 BLOCKED。G-S07-E 未运行。
- 恢复验证时先从 STEP-031 重审，依次复核 WP-016、017、022、024 受影响入口。可在 `python/` 执行 `uv run --locked pytest tests/unit/test_wp016_verify_gateway.py tests/security/test_wp016_verify_security.py tests/contract/test_wp017_verify_contract.py tests/contract/test_wp022_execution.py tests/integration/test_wp024_agent_runs.py`，专用库及其他门禁见[开发验证](../python/README.md#开发验证)。按下节恢复知识链前置。STEP-090 应覆盖空任务与小窗口、嵌套转义、工具结构、低优先级整条舍弃、冲突同批、超大必需项、父子片变动、撤权、计费预检和画像切换。未经授权不进行真实模型调用。

## 索引与检索 CI 修复

- 基线 `9848602`。代码 `c3fcb4d`、`64ed0ca` 修复 14 处 Ruff 和 4 处 mypy 错误。[复测报告](../evidence/20261230-python-ci-64ed0ca/report.md)及[原始结果](../evidence/20261230-python-ci-64ed0ca/results.json)记录 Windows 组 2,249 项通过，零跳过。未执行远程 CI 或实库迁移。
- 在 `python/` 复跑 `uv sync --locked`、`uv run --no-sync ruff check --config pyproject.toml src tests tools migrations ../tools`、`uv run --no-sync ruff format --check --config pyproject.toml src tests tools migrations ../tools` 和 `uv run --no-sync mypy`。WP-041 至 WP-044 仍待原定验证，先重审 STEP-073、复验 STEP-074。STEP-048 仍受容器环境阻塞，IN01、IN02、IN03 未提供。

## STEP-087 重排与父片回填已实施，尚未验收

- 本地 `python` 分支从 `c2ba7dc` 到 `f6064b7`。Windows PowerShell 下从仓库根执行 `python/.venv/Scripts/ruff.exe format --config python/pyproject.toml` 限本次九个源码文件，随后在独立 Git 工作树执行 `git add` 和代码 `git commit`，均退出 0。按用户指示未运行测试、校验门禁、Docker、数据库、远端投影或外部模型，无新增通过证据。
- [接入说明](../python/README.md#重排与父片回填)和[工作进程装配](../python/src/industrial_ai/bootstrap/retrieval.py)沿用同一次检索的固定问题和授权快照。通过 `RetrievalProfile.to_manifest()` 生成清单顶层字段。已启用的画像须装配 `EvidenceBindings` 和本次正文额度。M09 提供稳定的 `rerank` 意图及一次性授权票据，M03 只外发原问和至多 40 个受权子片，结果未知须先按 M02 对账。非关键任务只在独立评测和降级审批有效时使用 RRF。
- **权限变化**　所有画像均需 M01 按切片号和集合版本授予子片读权，包含未进入最终候选的分支命中。只有文档授权的旧配置会被拒绝。重排选出的至多 10 项另查父片读权，拒绝的父片不取正文。预算按 UTF-8 字节保守计量，保留原版、清洗版和片内范围，必要字面或额度不足显式返回 `NO_EVIDENCE`。后续只能引用 `ranking.passages` 中的证据，原问和证据不得写入日志。
- [DEF-051 至 DEF-054](DEFECTS.md) 来自源码审阅，均待复测。未改 M03 核心、既有切片写入、数据库结构和公开接口。WP-017 的既往证据不覆盖本次多原版外发适配器。WP-040 需复核单片读取与定位，WP-043 需复核旧画像及原始排名轨迹的逐片权限。STEP-086 未验收，本步仅记 IMPLEMENTED。STEP-088 未启动，TC-044-POS、NEG、SECURITY-2 和 X-PARENT-ACL 均为 NOT_RUN，TC-044-MODEL-1 缺 IN02 为 BLOCKED，G-S07-E 未运行。
- 恢复验证后先按下节从 STEP-073 重审、STEP-074 复验恢复至 STEP-086。可在 `python/` 执行 `uv run --locked pytest tests/unit/test_wp017_embedding_rerank.py tests/security/test_wp017_verify_security.py tests/contract/test_wp040_sets.py tests/integration/test_wp040_chunking.py`，专用库准备见[开发验证](../python/README.md#开发验证)。前置满足后重审 STEP-087，再于 STEP-088 补齐并执行越界及重复下标、停用供应商、未知费用、父片越权、等待中撤销、表格和公式定位、多来源去重、预算不足、关键业务禁止降级等场景。真实重排另需 IN02、逐对象批准与额度。STEP-089 实施范围见上节。

## STEP-085 混合检索已实施，尚未验收

- 本地 `python` 分支从 `cdabf2f` 到 `711da20`。在 Windows PowerShell 的独立 Git 工作树提交 Python 改动。`python/.venv/Scripts/ruff.exe format --config python/pyproject.toml` 限本步 11 个源码文件，随后对调整的两个索引文件再次排版。两次格式化、`git add`、代码 `git commit` 均退出 0。按用户要求未运行测试、校验门禁、Docker、数据库、向量服务或外部模型，没有新增验收证据。
- [工作进程入口](../python/src/industrial_ai/bootstrap/retrieval.py)运行前需要同一请求的智能体注册表、已接索引审批的知识目录、可信问题读取、实时策略和租约检查。清单字段及外发动作见[混合检索说明](../python/README.md#混合检索)。未新增迁移或公开 HTTP 接口。中文按固定词表和连续字面处理，最多三条保留条件的改写。每路上限 40，RRF 取 60，同路子片只贡献一次。返回前回查全部分支命中，空集标记 NO_EVIDENCE。稠密故障仅在已评测且当前获准时显式退回词法。原问和改写不能写日志。
- [DEF-048 至 DEF-050](DEFECTS.md) 来自源码审阅，均待复测。M04 仅增加批量读取固定依赖的入口，既有发布接口和 M03 网关未改，历史 WP-017、WP-018 证据不覆盖新查询路径。已重开的 WP-037 需覆盖智能体私有空间和目录授权。待验的 WP-041、WP-042 需复核共享嵌入适配器、远端读取和代际切换。STEP-084 未通过，STEP-085 仅记 IMPLEMENTED。STEP-086 未启动，TC-043-POS、NEG 为 NOT_RUN，真实联调与模型轨为 BLOCKED，G-S07-E 未运行。
- 恢复验证后先从 STEP-073 重审和 STEP-074 复验按图恢复至 STEP-084。可在 `python/` 补查 `uv run --locked pytest tests/unit/test_wp017_verify_core.py tests/unit/test_wp018_verify_core.py tests/unit/test_wp019_models.py tests/wp037 tests/contract/test_wp037_http.py`，专用库准备见[开发验证](../python/README.md#开发验证)。前置通过后审查 STEP-085，再于 STEP-086 补齐并执行策略隔离、条款及量值保护、同义改写、分支重复及并列、查询中撤权、投递漂移、空集和降级反例。真实联调还需 PostgreSQL、远端 Qdrant，模型轨另需 IN02、用途审批与预算。STEP-087 重排和父片回填尚未实施。

## STEP-083 索引修复与删除已实施，尚未验收

- 本地 `python` 分支基线 `6e16483`，代码 `6671d33`。Windows PowerShell 下使用独立 Git 工作树，`python/.venv/Scripts/ruff.exe format --config python/pyproject.toml` 限本次 16 个 Python 文件，随后对修改的三个文件再次排版。格式化、Git 暂存和代码提交均退出 0。按用户要求未执行测试、门禁、迁移、Docker、外部模型、远端投影或实际删除，无新增通过证据。
- [调用说明](../python/README.md#索引修复与删除)和[维护服务](../python/src/industrial_ai/knowledge/indexing/maintenance.py)包含按代际续扫、独立分页、差异清单、延迟复核孤儿、回源修复、条件删除及写后复查。持久化每页游标、首轮与复查报告、逐点批准和完成回执。既有发件箱增加可选的最早投递时间，默认即时领取方式不变。检查点、授权策略、真实批准和周期调度由受信运行时提供。维护使用会话级串行锁，需要保持会话的 PostgreSQL 连接及充足的独立事务连接。
- [0016](../python/migrations/versions/0016_projection_tombstone.py) 会锁定目录和原版，补录历史撤销和删除墓碑。上线前评估锁等待、历史数量和原件保留条件。[0017](../python/migrations/versions/0017_index_repair.py) 保存对账游标与逐点明细，两次扫描均占用存储。已有记录时不允许直接降级。历史墓碑没有伪造的事件，恢复时以最新墓碑和新的清扫请求号复核。原件仅在整份删除、保留到期、引用和保全核查及真实处置批准均满足后可清理。本机存储保留空标记，备份另行核查。
- [DEF-045 至 DEF-047](DEFECTS.md) 来自源码审阅，均待复测。WP-042 的九个唯一工程用例全部为 `NOT_RUN`。已重开的 WP-037、B03-E2E 及待验的 WP-040、WP-041 还需覆盖墓碑、消息重投和代际互斥。发件箱既往证据未覆盖新增的延迟领取路径。STEP-082 前置未通过，STEP-083 只登记 `IMPLEMENTED`，未启动 STEP-084，G-S06-E 未通过。
- 恢复验证后先按下节从 STEP-073 目录重审及 STEP-074 复验开始，按依赖恢复至 STEP-082。补查从 `python/` 执行 `uv run --locked pytest tests/unit/test_outbox.py tests/unit/test_wp010_recovery.py tests/wp037 tests/contract/test_wp037_http.py`，专用库环境要求见[开发验证](../python/README.md#开发验证)。前置通过后再审查 STEP-083，STEP-084 需覆盖三页以上错位、跨页中断、并发换版、等待期撤权、事件冲突、写后丢回执、延迟落点、处置意图恢复及原件缺失。真实 Qdrant 容器联调和 IN02 模型轨仍按原阻塞处理。

## STEP-081 向量索引与对账已实施，尚未验收

- 在本地 `python` 分支的 `e55961f` 基线上提交代码 `ce21c9a`，共 17 个文件。共享目录仍由并行工作使用，未切换分支。Windows PowerShell 下在独立工作树执行 Git 暂存和提交，改动的 Python 文件使用 `python/.venv/Scripts/ruff.exe format --config python/pyproject.toml` 排版，退出码均为 0。按本轮要求未运行测试、门禁、数据库迁移、容器或外部模型，没有新的验收证据。
- [装配与调用说明](../python/README.md#向量索引与代际切换)和[索引服务](../python/src/industrial_ai/knowledge/indexing/)已覆盖受权消费切片事件、精确版本建代、同空间授权复用、主库词法查询、向量回执、双向分页差异和检索抽查。发布接口只接受指定候选。切换前重新核验投影和审批，文档修订、绑定及事件同事务提交。未确认的模型调用保留意图，核清外部回执和费用前不得自动重发。
- [0015](../python/migrations/versions/0015_index_generation.py) 新增四张表并调整目录版本触发器。上线前需评估目录写锁与旧外部绑定，迁移不会回填审批。回退要求新增表全部为空。需要受信工作票据、审批与授权策略、远端 Qdrant 及已批准的外部模型和预算。默认应用不会自行启用这些端口。供应商未明示修订时依赖固定画像，词法使用 PostgreSQL simple 和原样子串。跨任务修复、墓碑及清理在 STEP-083，本轮未执行。
- [台账](LEDGER.json)登记 STEP-081 为 `IMPLEMENTED`。目录发布状态机、路由和访问复核改变，STEP-073 需重审，STEP-074 的 TC-037-POS、TC-037-NEG、TC-037-SECURITY-1、TC-037-INTEGRATION-2、M11-FUNC、M11-EDGE 及 STEP-076 的 B03-E2E 重开，旧证据仅适用于旧提交。解析与清洗算法未变，STEP-075 至 STEP-078 的工程状态待前置恢复。STEP-080、STEP-082 未启动，G-S06-E 未通过。TC-041-POS、TC-041-NEG 未运行，TC-041-INTEGRATION-1 因暂缓 Docker 阻塞，TC-041-MODEL-2 缺 IN02。未替代旧版结果或登记新通过。
- 恢复验证后先审查目录和迁移，再按前置顺序复核资料、解析、清洗和父子切片。由 `python/` 运行 `uv run --locked pytest tests/wp037 tests/contract/test_wp037_http.py`。仅在[专用隔离环境](../python/README.md#开发验证)执行 `uv run --locked pytest -o "addopts=-ra --strict-markers" tests/integration/test_wp037_catalog.py tests/integration/test_wp038_b03.py tests/integration/test_wp038_parser.py tests/integration/test_wp039_cleaning.py`。切片恢复步骤见下节。满足前置后再审查 STEP-081 并为 STEP-082 补齐用例，重点覆盖维度与空间变更、撤权、未知费用、错页、投影漂移、迟到代际、审批失效及并发切换。

## STEP-079 父子切片已实施，待工程审查和验证

- 基线 `45ad61c`，本地 `python` 分支代码 `a58b7a7`。共享目录有并行开发，使用独立 Git 工作树从最新目录基线快进 Python 分支，仅提交 Python 源码、[使用说明](../python/README.md#父子切片与原文定位)和执行记录。Windows PowerShell 下执行 `git merge --ff-only 45ad61c`、`python/.venv/Scripts/ruff.exe format --config python/pyproject.toml`（限七个改动的 Python 文件）及代码提交，退出码均为 0。按本轮指示未运行测试、门禁、迁移或 Docker，无新增通过证据。
- [分段规则](../python/src/industrial_ai/knowledge/chunking/)保持策略合同 `m14.1` 和表结构 `0014`。新增 `boundary_revision=2` 区分算法，处理段内条款、带空格的量值和跨页单位。初版集合可用原编号和同一组策略参数回查。新规则的切片须由受权工作进程另行生成，查询不会重建旧记录。
- [文档接口](../python/src/industrial_ai/interfaces/knowledge.py)的 `GET /api/v1/documents/{document_id}/chunks` 支持指定集合和单片，返回所属集合的父片数、子片数和筛选总数。完整记录累计上限 128 MiB，分页目标 4 MiB，单片完整返回。每次都复核原版访问权和完整集合，分页不能代替集合校验。
- [DEF-041 至 DEF-044](DEFECTS.md) 来自代码审阅，均待复测。WP-040 的四个工程 Case 仍为 `NOT_RUN`，既往目录迁移的结果仅覆盖旧版。WP-037、WP-038、WP-039 的原有业务实现未改，后续须回归共享文档接口及清洗到切片的授权链。缺 IN03，TC-040-HUMAN-1 阻塞。未启动 STEP-080，G-S06-E 未通过，STEP-081 尚缺前置。
- 恢复验证时先完成 STEP-079 工程审查，满足前置后再进入 STEP-080。从 `python/` 运行 `uv run --locked pytest tests/contract/test_wp040_text.py tests/contract/test_wp040_tables.py tests/contract/test_wp040_sets.py tests/contract/test_wp037_http.py`。专用回环库和 Redis 的隔离条件见 [Python 开发验证](../python/README.md#开发验证)。届时再单独执行 `uv run --locked pytest -o "addopts=-ra --strict-markers" tests/integration/test_wp040_chunking.py`。须补查旧集合固定回读、单片越权、段内条款、单位切换、定位预算及提前换页。Docker 继续暂缓，STEP-048、TC-024-E2E-1、G-S03-E 保持阻塞。

## 单仓三端目录迁移（2026-12-30）

- 基线 `a4b656c`，代码 `341aebe`。现在从 [python/](../python/README.md)、[java/](../java/README.md)、[web/](../web/README.md) 独立启动和测试。根级 `tools/` 保留冻结校验、历史证据和测试基线工具。旧交接命令记录其执行时的目录。Docker 仅有[规划](../docker/README.md)。
- [验证报告](../evidence/20261230-monorepo-341aebe/report.md)与[命令、退出码和摘要](../evidence/20261230-monorepo-341aebe/results.json)记录本次结果。Python 2,248 项和独占库集成 339 项通过，含 WP-011 专项复验 32 项。Java 227 项、Web 286 项、自动合并 40 项通过。浏览器已验证六页和八个业务操作。独立空库实测迁移头为 `0014`，未对原有数据库执行迁移。
- 接续时先在仓库根目录检查 `git status --short --branch`。进入 `python/` 后依次执行 `uv sync --locked --python 3.14`、`uv run --locked python ../tools/validate_starter.py --self-test`、`uv run --locked python ../tools/check_evidence.py` 和 `uv run --locked pytest tests/unit/test_gates.py tests/unit/test_wp011_ci.py -q`。完整分组和隔离要求见 [CI](../.github/workflows/ci.yml) 和本次报告。
- 执行图和正式状态未推进。STEP-048、TC-024-E2E-1、G-S03-E 保持 BLOCKED，STEP-049 仍有前置阻塞。S06 下一步为 STEP-079，当前 Git 已有父子切片实现和 0014 迁移，先按台账核对 WP-040 的实现和验收证据。IN01、IN02、IN03 仍待提供。远程 CI 和在线漏洞查询未执行。

## S06 清洗质量已通过工程验收

- STEP-077、STEP-078 已工程通过。代码 a4be4e7，证据与交接前 HEAD 为 6435e32。见 [WP-039 工程报告](../evidence/20261230-s06-a4be4e7/report.md)、[测试与复测](../evidence/20261230-s06-a4be4e7/results.json)、[清洗协议、资料 API 和实际表结构](../evidence/20261230-s06-a4be4e7/contracts.json)。前置 WP-037 和 WP-038 受共享文档合同、授权及接口变化影响，相关 152 和 171 项全部复验通过，DocumentIR 结构保持一致。
- WP-039 唯一工程用例 4/4。合成资料在 Windows、Python 3.14.5 上完成全量回归，1867 项离线及回环切片、326 项集成，零失败、零跳过。整体行覆盖 94.10%，分支 87.96%。DEF-032 至 DEF-039 已关闭。全项目 368 个验收 Case 中 100 个通过、7 个阻塞、261 个未执行。
- 迁移 0013，规则 m13.1。工作进程重建原主体授权后用 build_cleaner 和 consume 处理 knowledge.parsed。CleanIR.body 隐藏高置信重复页边，blocks 保留所有位置，restore 还原解析修订。GET cleaning 返回分级授权后的报告，字段对照和人工处置另需 APPROVE。已阅或要求更正均保留警告，不构成正式批准。
- TC-039-HUMAN-1、TC-038-HUMAN-2 仍待 IN03 授权、合规样本和人工对照。IN01、IN02 未提供，常驻调度和企业端口仍需接入。未使用真实客户资料、模型服务或生产系统。按用户要求暂缓 Docker，STEP-048、TC-024-E2E-1、G-S03-E 保持阻塞，STEP-049 前置未满足。S06 三个工作包工程通过，G-S06-E 仍未执行。下一可执行项为 STEP-079 父子切片，保留原始位置、清洗修订和表头锚点。
- 临时回环服务已停止。复测时激活 .venv，按报告配置专用回环 PostgreSQL 测试库与 Redis。执行 `python -m alembic upgrade head` 到 0013，再执行 `python -m pytest -o "addopts=-ra --strict-markers" -q tests/contract/test_wp039_normalize.py tests/contract/test_wp039_structure.py tests/contract/test_wp039_transform.py tests/integration/test_wp039_cleaning.py`。完整命令及环境见报告。下文为历史记录，当前状态以 LEDGER 为准。

## S06 多格式文档解析已通过工程验收

- STEP-075、STEP-076 工程通过。实现 fb4c4bd，最终代码 ed6e82e，归档 bfc16d8，交接前 HEAD 为 bfc16d8。见 [WP-038 报告](../evidence/20261230-s06-ed6e82e/report.md)、[测试及缺陷复测](../evidence/20261230-s06-ed6e82e/results.json)、[DocumentIR、OpenAPI 和实库合同](../evidence/20261230-s06-ed6e82e/contracts.json)。
- 唯一工程用例 6/6，包括 B03-E2E 的本机真实 HTTP 验证。离线组 1735 项、集成组 308 项，合计 2043 项，零失败、零跳过。行覆盖 93.72%，分支 87.35%。另做 8 次子进程入口验证。DEF-021 至 DEF-031 已复测关闭。WP-011 依赖门禁、私有注册表、WP-037 目录与鉴权均已回归。全项目 368 个 Case 中 96 个通过、6 个阻塞、266 个未执行。
- M11 扫描分级后由可信工作进程重建原主体授权，使用 build_parser 和 consume 消费 knowledge.ready。质量抽查与批量进度仅提供受权查询。生产身份、扫描端口、常驻调度与真实审批尚待接入。只读原生 PDF 文本，纯扫描件拒绝，文本限 UTF-8，工作簿不执行公式。未使用真实资料、OCR 或付费模型。
- TC-038-HUMAN-2 需 IN03 授权、脱敏与真实资料，保持 BLOCKED。IN01 和 IN02 仍缺。按用户要求跳过 Docker，STEP-048、TC-024-E2E-1 与 G-S03-E 继续阻塞，STEP-049 的工程前置未满足。S06 有两个工作包工程通过，阶段门禁尚未执行。下一项可实施 STEP-077，按 WP-039 建立确定性清洗规则、转换血缘、质量指标及异常人工处理。
- 复测须重新创建独占回环测试库和专用 Redis。本次临时服务已关闭。库名含 test，INDUSTRIAL_ENVIRONMENT 设为 test，INDUSTRIAL_DATABASE_URL 和 INDUSTRIAL_TEST_PG_URL 指向同一测试库，INDUSTRIAL_TEST_REDIS_URL 指向专用实例。激活 .venv 后执行 `python -m alembic upgrade head` 到 0012，再执行 `python -m pytest -o "addopts=-ra --strict-markers" -q tests/integration/test_wp038_parser.py tests/integration/test_wp038_b03.py`。全量命令与门禁见报告。以下为历史交接，当前状态以 LEDGER 为准。

## S06 知识目录及隔离上传已通过工程验收

- STEP-073、STEP-074 已工程通过。实现 1d477cc，最终复测 ce98192，归档 76e4f90。见[WP-037 报告](../evidence/20261229-s06-ce98192/report.md)、[测试及缺陷复测](../evidence/20261229-s06-ce98192/results.json)、[OpenAPI](../evidence/20261229-s06-ce98192/openapi.json)、[实际表结构](../evidence/20261229-s06-ce98192/schema.json)。
- 6 个唯一验收用例通过。数据库 0011。本机 1584 项离线、286 项集成测试通过，零失败、零跳过。新增 147 项。行覆盖 94.08%，分支 86.62%。DEF-014 至 DEF-020 已复测关闭。M05、迁移、鉴权、任务中心、开发切片均在全量复验中。全项目 368 个验收用例中 90 个通过，5 个阻塞，273 个未执行。
- 用户要求暂缓 Docker，本次未启动容器。STEP-048、G-S03-E 和 TC-024-E2E-1 保持 BLOCKED，STEP-049 依赖未满足。S06 仅 WP-037 通过，下一项可独立实施 STEP-075，开发保留出处的 PDF、DOCX、XLSX、CSV、TXT、MD 多格式解析。真实金样本评审仍需 IN03。IN01、IN02 仍缺，未调用线上模型或接触真实资料。
- 资料 API 需可信 agent_access、catalog_factory、M01 显式授权和受控私有目录。上传仅隔离登记，不自动批准扫描或发布。process 执行扫描分级，发布还需核验索引与批准。企业扫描、实际索引、审批、常驻调度及存储保留策略仍需单独装配和验证，本次用虚构端口回执。单文件暂限 8 MiB。
- 复测沿用下方命令，仅在新建独占回环测试库和专用 Redis 运行。测试库名须含 test，INDUSTRIAL_DATABASE_URL 和 INDUSTRIAL_TEST_PG_URL 指向同一库。迁移到 0011 后可加跑 `python -m pytest -o "addopts=-ra --strict-markers" -q tests/integration/test_wp037_catalog.py`。历史阶段的用例数量和数据库版本仅供复盘。

## S03 历史交接


## S03 运行纵向实现完成，容器验收阻塞

- 当前代码 2f1e869，证据提交 81415e2。详见 [WP-024 与 M09 补充证据](../evidence/20261229-s03-2f1e869/report.md)、[逐项记录](../evidence/20261229-s03-2f1e869/results.json)和 [WP-022/023 专项报告](../evidence/20261229-s03-c8ec168/report.md)。本机 1723 项通过、失败和跳过均为 0。行覆盖 93.89%，分支 85.93%。已复验注册、任务、恢复、会话、事件、人工待办。数据库版本 0010。
- [当前台账](LEDGER.json) 显示 STEP-001 至 046 工程通过，STEP-047 已实现，STEP-048 和 G-S03-E 阻塞，S03 工程必需 28/29。368 个验收用例中 84 项 PASS、5 项 BLOCKED、279 项 NOT_RUN。上次交接统计少计了 M09-FUNC、M09-EDGE 和 X-SSE-REVOKE，本次按唯一 Case ID 修正并补充分轨证据。
- 异步提交新增 POST /api/v1/agents/{agent_id}/runs，必须指定精确发布、用途、输入引用与摘要和截止时间。凭据解析、对象存储、动作准入、预算和模型网关通过服务端组合根装配。缺失依赖时拒绝运行。默认入口不使用测试身份、虚构模型或自动批准。生产常驻工作进程、真实身份与计费服务尚未联调。
- 当前最早待补为 STEP-048。Docker Desktop 在本机启动超时，Docker API 返回 500，WSL 报 HCS_E_SERVICE_NOT_AVAILABLE。未改系统配置，Docker Desktop 已恢复原停止状态。先在有可用容器引擎的隔离测试环境执行 docker version 和 docker info，再按 TC-024-E2E-1 验证容器内双智能体、慢请求、取消、幂等和进程重启。已有进程中断和本机 ASGI 证据不能代替该轨。STEP-049 依赖 STEP-048，尚不能开始。
- 按执行图，其他可独立推进的步骤为 STEP-073 知识空间及隔离上传、STEP-097 技能、STEP-099 工具注册。kb_slice 仅为本机开发切片。正式工作流、协同、知识索引、RAG/记忆、工业业务审核、评测、试点和生产不在本次通过范围。
- IN01 未提供阻塞 TC-013-E2E-3，IN02 未提供阻塞 TC-016-MODEL-1、TC-017-MODEL-1、TC-024-MODEL-2。真实客户资料、试点、外发、生产与收费模型均未经批准。远程 CI、在线漏洞库查询未运行。旧 CAS、授权、预算、对账和联合发布专项分支覆盖仍低于建议值。见[缺陷与复测](DEFECTS.md)。
- [S01 与 S02 复验](../evidence/20261229-s02-a4fd64b/report.md)、[智能体注册](../evidence/20261229-s03-36442f3/report.md)、[任务中心](../evidence/20261229-s03-6e3139e/report.md)和[故障恢复](../evidence/20261229-s03-28c00f5/report.md)保留历史命令与结果。

## 复测命令

验证机使用 Windows、Python 3.14.5、PostgreSQL 16.14、Redis 5.0.14.1。以下命令在项目根目录的锁定虚拟环境运行。仅在独占可清空的本地测试库和专用 Redis 执行集成测试，先确认 `INDUSTRIAL_DATABASE_URL` 与 `INDUSTRIAL_TEST_PG_URL` 指向同一隔离测试库，`INDUSTRIAL_TEST_REDIS_URL` 使用专用实例的 0 号库。迁移回退在新建的独立 schema 内验证。完整集成测试仍会清空 Redis、终止自建测试进程并断开测试连接。

```powershell
.\.venv\Scripts\python.exe -X utf8 tools/validate_starter.py --self-test
.\.venv\Scripts\python.exe -X utf8 tools/check_evidence.py
.\.venv\Scripts\python.exe -m alembic upgrade head
.\.venv\Scripts\python.exe -m pytest -o "addopts=-ra --strict-markers" tests/unit tests/security tests/contract tests/integration/kb_slice -q
.\.venv\Scripts\python.exe -m pytest -o "addopts=-ra --strict-markers" tests/integration --ignore=tests/integration/kb_slice -q
```

在 `2f1e869` 复验时，前一组 1462 项、后一组 261 项通过，失败与跳过均为 0。额外执行 python -m pytest -m e2e tests/integration/test_wp024_agent_runs.py 可单独复测本机任务中心六项。覆盖、构建、静态门禁和迁移证据见上述归档。ORM 模块继续使用 Python 3.14 原生注解，冻结规格和执行图不随代码格式化。

## README 文档更新（基于 f2b6a8d）
- 补充系统架构、技术栈、Agent、Skill、RAG 和本地探针示例。仅更新 README 的冻结摘要并固定 LF。未修改规格、执行图和验收结论。
- 使用已有 Python 3.14.5 环境复测。按 README 快速开始运行静态自检和探针测试（4 项通过），本机 /healthz 与 /readyz 均返回 200。无需外发或真实模型。
- 台账下一步仍为 STEP-025，接续前核对工作区已有 S02 改动。外部输入阻塞范围不变。
- README 改用 docs/diagrams/ 下的四张 PNG，保留同名 SVG 源图。后续修改架构图时同步导出 PNG。已检查本地链接、SVG 结构和 PNG 预览，工程状态不变。
- 仅扩充 README 系统架构章节，新增任务恢复、模型网关、数据一致性三组 PNG/SVG。已核对图片、相对链接与冻结摘要，未变更工程验收状态。
- 架构补充覆盖共享资产与独立发布、上下文与记忆边界、事实变更及成果复审。新增 profiles、delivery 两组图。静态校验与本地链接、图源检查通过，未执行产品验收。
- README 增补工作流编译、多租户授权、记忆、上下文、反馈评测和工业资产六个设计专题及六组 PNG/SVG。核对全部 20 种节点、12 类资产、15 组图和页内链接。复测 .venv\Scripts\python.exe -X utf8 tools/validate_starter.py --self-test，工程进度与 STEP-025 前置条件未变。

## Java 管理台角色、登录、文件与短信日志（2026-12-30）

- `7196faa` 增加密码与登录配置、短信日志，补齐角色数据范围与操作授权、双令牌轮换、个人头像和站点图片、配置文件导入、分片续传、文件预览、S3 参数及日志摘要。原有管理登记仍是必需条件，前端页面与接口见[管理台操作说明](../java/kb-system/README.md)。
- [复验记录](../evidence/20261230-java-7196faa/report.md)含工作区和独立检出各 477 项通过、相同 JAR 摘要、浏览器主流程及重启 352 次管理请求和 Java/Python 本机知识库联调 20 次请求。第 4 版快照验证首次成功保存后写入第 5 版。独立检出规格自检通过，保留共享工作区已有 STEP-035 前置失败。
- 在 `java/` 运行 `mvn -B -ntp -C clean verify`，再按[浏览器复验](../java/kb-system/README.md#浏览器复验)验证新实例与重启。涉及权限、文件、配置或依赖变更后复跑这两轮及知识库联调。外部身份与联系方式验证、短信邮件实发、自动回执、对象传输和生产环境未接入。后续接入需取得相应服务与授权。

## Java 租户、通信配置和客户端会话（2026-12-30）

- `cc03c86` 增加租户管理、套餐、短信配置、邮件配置、客户端配置和分析页。身份和应用按当前空间路由，启停与到期即时校验。配置只存引用名，预览不外发。客户端按登记凭据绑定。
- [复验记录](../evidence/20261230-java-cc03c86/report.md)含两轮 423 项测试、浏览器主流程及重启 234 次管理请求、20 次本机知识库请求、旧快照升级和缺失主体文件保护。独立检出静态校验通过。共享工作区另有 STEP-035 前置未通过，未改 Python 台账。
- 从 `java/` 运行 `mvn -B -ntp clean verify` 和 `pwsh -NoProfile -File ./scripts/Start-KbSystem.ps1`，按[双租户说明](../java/kb-system/README.md#试用两个租户)操作。变更权限、会话或存储后复跑主流程和重启测试。恢复实例需同时保留两份主体文件与快照。真实服务商、企业身份、数据库和生产部署均待单独接入与授权。

## Java 应用管理、任务调度与代码生成（2026-12-30）

- `389ee6e` 在本机管理员「开发与调度」增加应用管理、任务管理、任务日志和代码生成。密钥只在签发时显示，应用可读状态和被授权字典。固定频率和 UTC Cron 驱动三种内置巡检。导入离线表结构可保存字段映射、预览和下载 Java、SQL、Vue 及 TypeScript。
- [复验记录](../evidence/20261230-java-389ee6e/report.md)含两轮独立的 391 项 Maven 测试、浏览器主流程 82 次请求及重启 40 次请求。两次下载内容一致，真实 ZIP 经过编译和虚构设备样例复验。失败及整改见 DEF-JAVA-009 至 012。未改 Python 执行图及台账。
- 从 `java/` 运行 `mvn -B -ntp clean verify` 和 `pwsh -NoProfile -File ./scripts/Start-KbSystem.ps1`，按[操作说明](../java/kb-system/README.md#开发与调度)试用。更改权限、快照、调度或模板后应重跑双用户流程、重启及生成物测试。下一步可在独立开发宿主验证行级权限和业务校验。企业身份、外部网关、分布式调度及生产部署均未接入。

## Java 管理台基础功能补齐（2026-12-30）

- `f69d1b3` 延续下文第一批系统管理功能。新增工作台、个人中心、定向和定时公告、消息中心、私有文件及回收站、存储配置、登录安全、在线会话与系统日志。补充用户及部门导入导出、批量角色分配、字典颜色、站点图标和主题。新接口先 `POST /api/v1/system/login`，后续同时携带 Bearer 和 `X-System-Session`。已有管理快照首次成功写入时升级。
- [复验记录](../evidence/20261230-java-57d172e/report.md)含 345 项 Maven 测试、双用户浏览器 54 次请求、重启 21 次请求和原知识库接口 20 次联调。`57d172e` 复用本机登记检查进程，保留逐请求身份与文件权限复核。首次构建及退出 503 记录在 DEF-JAVA-008。仓库内其他工作包及 Python 台账独立维护。
- 从 `java/` 运行 `mvn -B -ntp clean verify`，使用 `pwsh -NoProfile -File ./scripts/Start-KbSystem.ps1` 试用。修改管理接口、权限、持久化或页面后按[操作说明](../java/kb-system/README.md)在独立实例执行两轮浏览器检查，再单独运行 `pwsh -NoProfile -File ./scripts/Test-KbLocal.ps1`。下一项可独立验证 Windows 持续负载下的并发容量。企业身份、外发和生产存储仍待独立授权与验证。

## Java 操作日志、分页与系统管理（2026-12-30）

- 本机 Java 分支独立于 Python 工作包。分页 `2a561a6`、离线看板 `d4e384d`、Windows 日志编码 `bde7f02` 及双用户脚本 `813aa43` 的[复验记录](../evidence/20261230-java-bde7f02/report.md)包含 251 项串行测试与 20 次本机业务请求。
- 系统管理 `7b251cc` 增加用户、角色、菜单、部门、字典及站点参数，见[功能对照和接口](../java/kb-system/README.md)。[管理台复验](../evidence/20261230-java-7b251cc/report.md)记录独立构建 284 项全通过，工作区定向重建 55 项全通过，两个 JAR 摘要一致。默认不开启，独立验证采用本机虚构主体，未调整八项知识库接口或 Python 台账。
- 从 `java/` 运行 `mvn -B -ntp clean verify`，随后运行 `pwsh -NoProfile -File ./scripts/Start-KbSystem.ps1`。使用终端提示的私有凭据在 `/system/` 验证，退出后可单独执行 `pwsh -NoProfile -File ./scripts/Test-KbLocal.ps1`。避免 IDE 与 Maven 同时写 target。重改权限、存储或接口后需复跑 SystemServiceTest、LocalSystemStoreTest、SystemHttpTest、KbExposedSurfaceTest 与浏览器双用户流程。
- 可继续补本机站内公告和个人中心。企业身份仍缺 IN01，不将本机管理角色映射为正式权限。未触发外发、收费、远程 CI 或生产部署。

## 知识库 Java 与 Web 工程重构（独立于 Python 阶段）

- 原始基线 `97d412a`。已拆分三个 Maven 模块及 Vue 工程目录，保留六页界面、八项 API 和原启动地址。源码树、失败与复测见[工程报告](../evidence/kb-continew-97d412a.md)。
- 在 Windows 上从 `services/java` 执行 `mvn -B -ntp clean verify`。在 `web` 使用 Node 22.23.4 执行 `npm ci`、`npm run lint`、`npm test`、`npm run build`。Java 27 项、Web 270 项通过。后续若调整布局或授权链路，重新运行浏览器对比和本机三端联调。
- 本次未推进 Python 执行图。接续前以实时 LEDGER 和并行工作区为准。企业身份与真实外部输入仍按原规则核验，远程 CI 和正式验收未执行。

## 玄链知库首页文档

- 基于 `45ad61c` 整理[中文首页](../README.md)及[英文首页](../README_EN.md)，页首可双向切换语言，原有架构专题保留在[平台架构与业务设计](../docs/architecture/platform-design.md)。[五张预览图](../docs/previews/)取自虚构设计场景 B02.04、B04.03、B05.03、B14.03、B08.05，两版保留相同的中文界面。架构总览、检索、协作和三幅功能示意图各有中英文版本。冻结清单只更新 README.md 的摘要。
- 首页采用用户选定的「玄链知库（XuanLink）」名称与蓝色旋纹，提供[横版 SVG](../docs/brand/xuanlink.svg)、[独立图标](../docs/brand/mark.svg)和[透明 PNG](../docs/previews/brand.png)。两份 SVG 和[架构总览](../docs/diagrams/platform-overview.svg)均适配浅色、深色背景。五张截图在隔离的预览页面替换标志及名称后采集，保留应用源码和设计验收基准。
- 首页以企业级知识库、智能体和可视化工作流介绍平台。第二部分「UI 展示」仅放置五张可打开原图的截图，第三部分「功能概览」按领域概述设计要点，另表列出组件与格式。第四部分「架构设计」先展示总览图，检索与协作细节可展开查看。第五部分「主要功能展示」用虚构资料配合[问答引用](../docs/diagrams/feature-knowledge-qa.svg)、[多智能体协作](../docs/diagrams/feature-agent-team.svg)、[可视化工作流](../docs/diagrams/feature-workflow.svg)三张示意图说明设计。第六部分「技术栈」独立列出组件、技术选型和主要用途。检索示例 `HR-001 年假` 已用 `lexical_terms` 核对。本次调整仅涉及文档，业务规格和验收范围不变。
- 本机问答与 RAG 设计分开说明。中文与编号混合检索示例经 [lexical_terms](../python/src/industrial_ai/kb_slice/corpus.py) 核对。在 `python/` 运行 `.\.venv\Scripts\python.exe -X utf8 -m pytest -q tests/unit/kb_slice/test_kb_state.py::test_lexical_sources_limits_and_no_match tests/contract/kb_slice/test_kb_http.py::test_eight_operations_extract_history_and_topk`，2 项通过。产线、指标和引用之间的关联按事实核对设计描述。
- 本地核对相对路径、图片原图和 320、390、1024 像素宽度的 Markdown 渲染。根目录复查命令为 `.\.venv\Scripts\python.exe -X utf8 tools/validate_starter.py --self-test` 和 `.\.venv\Scripts\python.exe -X utf8 tools/check_evidence.py`。本次文档变更不影响业务用例，未更改台账。同步 `9848602` 后，STEP-048 仍受容器环境阻塞。独立工作按台账和 STEP-087 的交接记录从 STEP-073 重审、STEP-074 复验接续，IN01、IN02、IN03 的限制不变。

## Python 开源选型与后续迭代

- [AGENTS.md 第 2.1 节](../AGENTS.md)要求每个模块开发前先查 GitHub。先让基础版可用，再根据实际问题查阅[开源选型与迭代方向](../docs/research/python-open-source-reuse.md)。未安装候选包，未改业务代码、依赖锁或验收状态。本次仅同步清单中 AGENTS.md 的摘要，不影响既有业务用例。
- 继续按台账重审 STEP-073、复验 STEP-074，STEP-048 及 IN01–IN03 的阻塞情况不变。文档与清单可在仓库根目录用 `.\python\.venv\Scripts\python.exe -X utf8 tools/validate_starter.py --self-test` 和 `.\python\.venv\Scripts\python.exe -X utf8 tools/check_evidence.py` 复查。
