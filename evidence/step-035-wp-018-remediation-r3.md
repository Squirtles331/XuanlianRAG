# DS-0057｜STEP-035 WP-018 实施 · 第 3 轮整改（R3）证据

- 执行者：A13 Python 开发智能体·DS
- 时间：2026-12-26（UTC+08:00）
- 基线：`6161b7204a8e5157679816ab07c826f0c955da5e`（R2 commit；本轮回退不可改写，追加 commit，未 amend/rebase）
- 分支：`feat/ds-DS-0042-step-035-wp-018-impl`
- worktree：`C:\Users\s\Doubao\chats\2026-12-22\new-chat\enterprise-agent-team\workspace\ds\A13-python\worktrees\DS-0042`
- 被整改报告：A17 DS-0054（DEFECT-05 未闭环 / DEFECT-06 新回归）、A18 DS-0055（R2-L-01 残余 ReDoS 新写法）
- 结论先行：**R3 采用路线 A「安全正则子集」：`ConfigFieldSpec.pattern` 仅接受严格单字符原子+量词线性子集，其余注册/值校验阶段 `MODEL_SCHEMA_INVALID` 拒绝，不再使用 R1/R2 启发式黑名单。** A17 3 例 + A18 2 例 + R1/R2 既有样例全部拒绝；A17 DEFECT-06 的合法 pattern 正例全部可注册并正确匹配。新 commit sha 见回执 `deliverables/DS-0042/DS-0042-A13-remediation-r3-receipt.md`。仅工程自检，不宣称 PASS / 验收。

## 1. R3 问题 → 修复 → 验证

| 编号 | 问题 | 修复 | 验证 |
|---|---|---|---|
| **R3-01 / A17 DEFECT-05 + A18 R2-L-01**（阻断，最后残余） | R2 量词原子启发式看不见 `?`（`a?`×30+`b`、`(a?)(a?)…b`、`(?:a?){30}a{30}b`）且按文本比较字符类（`[a]*[a-a]*[aa]*[a\x61]*b`）、未量词交替组（`(a|aa)`×30+`b`）仍注册成功并在 `re.fullmatch` 上 >6s/18s | 放弃启发式黑名单，改为**严格安全正则子集解析器** `_parse_safe_pattern`：只允许单字符原子+量词序列；禁分组/交替/环视/内联标志/反向引用/`.`/`?` 量词/lazy；并把字符类解析为**实际字符集合**做交集判定（不是文本比较）；相邻带量词原子必须字符集不交，量词之间固定原子须与两侧量词字符集均不交；同时保留 pattern ≤256、重复上限 ≤1000、输入 max_length。`check_value_issues` 也在执行 `re.fullmatch` 前调用子集校验（未注册的 `ConfigFieldSpec` 也无法执行非法 pattern）。 | `tests/unit/test_wp018_r3_remediation.py` 3 例 + `tests/security/test_wp018_r3_security.py` 2 例。恶意列表含 A17 3 例、A18 2 例、R1/R2 旧样例、`a??b`、`a+?`、`(?:a|b)+`、`\d+\d+`、`a+a+a`、`a{2}a{2}`、`[a-z]+[0-9a-z]+`、`(?i)…`、`[^a-z]+`、`\D+` 等全部 `_parse_safe_pattern=None` / `_pattern_has_dangerous_quantifier=True` / 注册 `MODEL_SCHEMA_INVALID`；直接值校验也返回 issue 且不执行 `re`。A17 R2 hunt 探针重跑：R2 全部危险写法 `dangerous=True register=MODEL_SCHEMA_INVALID`，无任何 `register=OK` / `dangerous=False`。 |
| **R3-02 / A17 DEFECT-06**（中，R2 误杀回归） | R2「同一原子被量词 ≥2 次即拒」误杀 `\d+\.\d+`、`\d{4}-\d{2}-\d{2}`、`\w+@\w+\.\w+`、`[a-z]+\s+[a-z]+`、`[a-z]+_[a-z]+`、`\d+-\d+`、`[A-Za-z]+ [A-Za-z]+` 等安全 pattern | 安全子集只要求**模糊边界不重叠**：同一原子/同类被量词多次出现，只要中间有与两侧字符集均不交的固定字面量（`\.`、`-`、`@`、空白、`_`）即允许；相邻量词原子（如 `\d+` 与 `\w+`、`[a-z]+` 与 `\d+`）若字符集相交则拒，若像 `[a-z]+` 与 `\s+` 那样不交则允许（满足必须正例 `[a-z]+\s+[a-z]+`）。 | `tests/unit/test_wp018_r3_remediation.py::test_r3_safe_subset_accepts_required_positive_patterns_and_matches` 逐 pattern 注册、匹配正例与负例；`test_r3_safe_subset_structure_rules_are_explicit` 明确结构边界。必须 5 个正例 `\d+\.\d+`、`\d{4}-\d{2}-\d{2}`、`\w+@\w+\.\w+`、`[a-z]+\s+[a-z]+`、`[a-z]+_[a-z]+` 全部可注册并正确匹配（`12.34`/`2026-12-26`/`user@example.com`/`hello world`/`foo_bar`），另验证 `\d+-\d+`、`[A-Za-z]+ [A-Za-z]+`、`^[a-z]+$`、`\d{2,}-\d{2,}`、`[a-z][a-z0-9_-]*`。 |
| **R3-03 回归** | 其余 R1/R2 已闭环项不得回退 | 仅改 `config_schema.py` 的 pattern 校验/执行守卫；未改 R2 正向目录、受保护字段、schema_ref 绑定、tenant、Clock、错误类型、类型化异常、深度上限、迁移/契约/service/pg_store；未改任何既有测试 | 全量见第 4 节：unit 584 / contract 75 / security 95 / integration 110，0 failed/0 skipped；R1/R2 的原有测试全部保留通过。 |

## 2. 安全正则子集（形式化规则）

实现：`src/industrial_ai/platform/releases/config_schema.py` 的 `_parse_safe_pattern`（以及 `_parse_safe_escape`、`_parse_character_class`、`_read_safe_quantifier`）；`_pattern_has_dangerous_quantifier` 现定义为「不在安全子集 / 语法非法 / 超限」= True（保留旧函数名供兼容）。

**语法（仅允许，白名单语法）**
1. **原子**（都恰好消费 1 个字符，或作为类集合）：
   - 可打印 ASCII 字面量（0x20–0x7E，除 regex 元字符必须转义）；
   - 转义类 `\d`（0-9）、`\w`（A-Za-z0-9_，交集判定按 ASCII 集合）、`\s`（空格/\t/\n/\r/\f/\v）；
   - `\xHH`（仅可打印 ASCII 0x20–0x7E）与标点转义字面量（如 `\.` `\-` `\_` `\@` 等）；
   - 正字符类 `[...]`：ASCII 字面量/范围/上述 `\d\w\s`、`\xHH`；不支持 `[^...]` 取反、空类、嵌套类。
   - `^` 只允许出现在 pattern 开头，`$` 只允许出现在 pattern 结尾（`re.fullmatch` 语义下作为边界锚点；中间出现拒绝）；不支持其它锚点转义。
2. **量词**（只作用于单个上述原子）：`*`、`+`、`{m}`、`{m,n}`、`{m,}`；`m/n` 数值必须 ≤ `MAX_REGEX_REPETITION=1000` 且 `n≥m`；`?` 一律不支持（含 lazy `*?`/`+?`/`{..}?`）；禁止嵌套/连续量词（如 `a**`、`a{2}{3}`）。
3. **明确禁止**：分组 `(...)`/`(?:...)`/命名组、交替 `|`、未转义 `.`、反向引用 `\1`、环视 `(?=)`/`(?!)`、内联标志 `(?i)`/`(?x)`、`\D/\W/\S`、`[^...]`、非 ASCII 字符、任何其他转义、空 pattern 可合法（仅匹配空串）。
4. **确定性/安全性约束（保证无指数回溯）**：
   - 记带量词原子从左到右为 Q1…Qk；对每一对相邻的 Q(i),Q(i+1)：
     - 若二者紧邻（中间没有固定原子），则 `charset(Qi) ∩ charset(Q(i+1)) = ∅`；
     - 若二者之间隔着若干无量化原子 F，则每个 `charset(F)` 必须同时与 `charset(Qi)`、`charset(Q(i+1))` 不相交。
   - **为什么线性**：语法是单字符原子的顺序串（无分组/交替/分支回溯选择）。相邻量词原子字符集不交时，每个量词的结束位置由「第一个不属于该字符集的字符」唯一决定；量词间固定原子与两侧字符集不交时，固定原子边界也唯一。因此整个 pattern 是**确定性的单字符正则（one-unambiguous）**：量词边界无歧义、块间不能互相吞字符，Python `re` 在该结构上只做每个量词一次线性扫描（有界量词最多 1000 次尝试/块），不会出现指数级回溯选择。此条件比「禁止所有相邻量词」更精确，目的是允许必须正例 `[a-z]+\s+[a-z]+`（`[a-z]` 与 `\s` 字符集不交）与 `[a-z]+_[a-z]+`。
5. **执行面**：合法子集才允许到 `re.fullmatch`；`validate_schema_issues`（注册阶段）与 `check_value_issues`（值校验阶段）都先校验；非法 pattern 在注册阶段返回 `MODEL_SCHEMA_INVALID`，直接值校验返回 issue 且不进入 `re`。未引入 RE2/新依赖，未改 `uv.lock`。

**正例（必须全过，全部带匹配测试）**
`\d+\.\d+`、`\d{4}-\d{2}-\d{2}`、`\w+@\w+\.\w+`、`[a-z]+\s+[a-z]+`、`[a-z]+_[a-z]+`；附加正例 `\d+-\d+`、`[A-Za-z]+ [A-Za-z]+`、`^[a-z]+$`、`\d{2,}-\d{2,}`、`[a-z][a-z0-9_-]*`。
**`(?i)` 明确不支持**（内联标志 `(?i)`/`(?x)` 等属于分组语法，被安全子集拒绝；我们已在模块/函数 docstring 与测试中断言拒绝；按 A01 说明「若不允许请同步改测试说明」记录）。

**反例（全部在注册阶段拒绝；结构性原因，不是样例黑名单）**

| 反例（代表） | 拒绝原因 |
|---|---|
| `a?`×30+`b` | `?` 可选量词不在子集（且 `a?a?` 是相邻重叠量词） |
| `(a?)(a?)…b` | 分组 `(...)` 不在子集 |
| `(?:a?){30}a{30}b` | 非捕获分组/组量词不在子集 |
| `[a]*[a-a]*[aa]*[a\x61]*b` | 四个相邻带量词字符类解析后字符集都为 `{a}` → 相邻量词原子相交 |
| `(a|aa)`×30+`b` | 分组+交替不在子集 |
| `a*a*…b`、`a+a+…b`、`a{1,1000}…b` | 相邻带量词原子字符集 `{a}` 相交 |
| `.*.*…x` | 未转义 `.` 不在子集（且重复重叠） |
| `[a-z]*[a-z]*…x` | 相邻带量词字符类字符集相同 → 相交 |
| `(a+)+$`、`([a-z]+)*$`、`(a|aa)+$` | 分组/交替/嵌套量词不在子集 |
| `a{5000}`、`a{1,1001}` | 重复次数 >1000 |
| `\d+\d+\d+x`、`\d+\d+`、`a+a+a`、`a{2}a{2}`、`[a-z]+[a-z0-9]+` | 相邻或被固定原子隔开的量词字符集相交 |
| `(?i)[a-z]+ [a-z]+`、`[^a-z]+`、`\D+`、`a|b`、`.`、`\1`、`(a+)\1+\1+b`、lookahead/verbose 等 | 内联标志/取反类/负向转义/交替/点/反向引用/环视/`(?x)` 均不在子集（A17 probe_r2_hunt 全部 `dangerous=True register=MODEL_SCHEMA_INVALID`） |

## 3. 计时（实测，`uv run python` 2026-12-26）

- R3 恶意 5 例（A17 3 + A18 2）每个 `register_config_schema` 用时 **0.015–0.097 ms**（均 `MODEL_SCHEMA_INVALID`）；同 pattern 直接 `check_value_issues(..., "a"*30+"!")` 用时 **0.004–0.017 ms**，返回 1 个 value issue，不调用 `re.fullmatch`。
- R3 正例 5 例每个注册+匹配 `check_value_issues` 用时 **0.056–0.077 ms**，均通过。
- 对比 R2 报告：`a?`×30 在旧代码 `re.fullmatch` >6s；现在在进入 `re` 前即拒绝。
- 注：计时是单机单次观测；`tests/unit/test_wp018_r3_remediation.py::test_r3_unsafe_patterns_rejected_at_registration_and_value_check_fast` 有 <2s 合计断言，`test_r2_redos_rejection_is_constant_time_and_never_retraces` 有 <1s 断言。

## 4. 改动文件 / 行数 / 全量验证

改动（`6161b72..HEAD`，R3 只改 `config_schema.py` + 新 2 个测试文件 + 本证据）：

| 文件 | + | − |
|---|---:|---:|
| `src/industrial_ai/platform/releases/config_schema.py` | 234 | 143 |
| `tests/unit/test_wp018_r3_remediation.py`（新） | 184 | 0 |
| `tests/security/test_wp018_r3_security.py`（新） | 99 | 0 |
| `evidence/step-035-wp-018-remediation-r3.md`（本证据，新） | 见 `git show --stat` | 0 |

- 未改既有测试（R1/R2 断言均保留）；未改迁移、contracts、service、pg_store、冻结域（`specs/**`、`execution/**`、`PACKAGE_MANIFEST.sha256`、`pyproject.toml`、`uv.lock`、`tests/conftest.py`）；未改 A16/A17/A18 他人 worktree；未 push / 未 amend。

| 命令 | passed | failed | skipped | exit |
|---|---:|---:|---:|---:|
| `uv run pytest tests/unit -q`（不设置集成库环境变量） | **584** | 0 | 0 | **0** |
| `uv run pytest tests/contract -q` | **75** | 0 | 0 | **0** |
| `uv run pytest tests/security -q` | **95** | 0 | 0 | **0** |
| `INDUSTRIAL_TEST_PG_URL=…/ds0042_wp018_r1 INDUSTRIAL_DATABASE_URL=…/ds0042_wp018_r1 INDUSTRIAL_TEST_REDIS_URL=redis://localhost:6379/11 uv run pytest tests/integration -q -m integration` | **110** | 0 | 0 | **0** |
| `uv run ruff check src tests tools migrations` | — | — | — | **0**（All checks passed） |
| `uv run mypy` | — | — | — | **0**（54 source files, no issues） |
| `uv run python tools/check_comments.py` | — | — | — | **0** |
| `uv run python tools/check_architecture.py` | — | — | — | **0** |
| `uv run python tools/check_secrets.py` | — | — | — | **0** |
| `uv run python tools/validate_starter.py --self-test` | — | — | — | **0**（Negative fixture checks: 4；Static package PASS 27 modules/156 steps/368 cases/17 gates） |
| `uv run alembic heads` / `current` / `downgrade 0005` / `upgrade head` / `current`（隔离 PG） | — | — | — | **0**（`0006 (head)`；down/up 可逆成功） |
| `git diff --check` | — | — | — | **0** |
| A17 `probe_r2_hunt.py`（针对 R3 代码重跑，只读） | — | — | — | **0**；R2 的 `?`/同义字符类/交替等全部 `dangerous=True register=MODEL_SCHEMA_INVALID`；HUNT2 18/18 合法字段 `register=OK`；无任何 `register=OK`/`dangerous=False` 的危险候选 |
| R3 计时脚本（5 恶意 + 5 正例） | — | — | — | **0**（见第 3 节数值） |

- 计数变化：unit 581→584（+3 R3 单测）、contract 75→75、security 93→95（+2 R3 安全测试）、integration 110→110；新增 R3 测试 5 例全部通过、0 failed/0 skipped；R1/R2 原有测试全部保留通过。
- 隔离环境：Python 3.14.5、PostgreSQL 16.14、Redis 5.0.14.1；PG `ds0042_wp018_r1`（0006 head）；Redis db11（未 FLUSH 共享 db/未触碰他人数据）。

## 5. 未验证边界 / 遗留

- 仅 A13 工程自检，不宣称 PASS/验收；未写 LEDGER/HANDOFF、未做 A16/A17/A18/A04 独立复验。
- 无真实模型/Provider/外发/客户数据/生产审批；未做生产迁移窗口/备份恢复演练；M09 runtime 仍未接 `pin_for_run`/`resolve_for_run`；无 HTTP/OpenAPI 路由；未写 M01 audit_event。
- 安全子集是**有意的功能收窄**：不支持 `(?i)`/`(?x)`、分组、交替、反向引用、环视、`.`、`?`（可选量词及 lazy）、`[^...]`、`\D/\W/\S`、非 ASCII；`{m}`/`{m,n}`/`{m,}` 支持且数值须 ≤1000（`{m,}` 为开放上界，`m≤1000`）。现有 R1/R2 测试中使用的 pattern 均落在此子集内（`[a-z]+`、`[a-z][a-z0-9_-]*`、`[A-Za-z][A-Za-z0-9 _-]{0,31}`、`[a-z]{1,8}`）；如后续业务需要子集外能力，建议走改版/评审，不在本包内放宽。
- 仍使用 Python `re.fullmatch`（零新依赖，未引入 RE2/超时隔离）；安全性来自结构性确定性子集 + 注册/值校验双重门禁。线性性为结构化论证（非形式化验证）；未对子集外 pattern 执行 `re`，也未对 `re` 引擎本身做进程隔离/超时。
- A17 R2 `probe_r2_hunt.py` 的旧内部诊断函数 `_collect_quantified_atoms` 仅保留兼容输出（安全子集外返回空列表，不参与安全判定）；A18 R2 绕过探针若按其旧「漏洞仍存在」断言会失败，应以 R3 新测试/计时为准（本轮已覆盖其两个 pattern）。
- R1 原有未修观察项（OBS-01 旧 digest 不回填、OBS-02 读路径 FOR UPDATE 性能、OBS-03 traffic_key 默认、OBS-04/O-04 CAS opt-in None、OBS-06 审计未写、OBS-08 依赖逐个活检、O-01 authorization_probe 默认 None 等）保持前轮 evidence 说明，本轮未改。

## 6. 自检结论

- **R3-01（A17 DEFECT-05 + A18 R2-L-01）已修**：安全子集拒绝 `a?`×30+`b`、`(a?)`×30+`b`、`(?:a?){30}a{30}b`、`[a]*[a-a]*[aa]*[a\x61]*b`、`(a|aa)`×30+`b` 及 R1/R2 全部旧样例；均在注册阶段 `MODEL_SCHEMA_INVALID`，直接值校验也不执行 `re`；计时 0.015–0.097ms（注册）/0.004–0.017ms（值校验）。
- **R3-02（A17 DEFECT-06）已修**：`\d+\.\d+`、`\d{4}-\d{2}-\d{2}`、`\w+@\w+\.\w+`、`[a-z]+\s+[a-z]+`、`[a-z]+_[a-z]+` 全部可注册并匹配；`(?i)` 不支持并已记录。
- **R3-03**：全量回归 unit 584 / contract 75 / security 95 / integration 110 passed；静态门禁全 exit 0；alembic 0006 head：down/up 可逆成功。**仅工程自检，不代表 PASS / 验收结果。**
