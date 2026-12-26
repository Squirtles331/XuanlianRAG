# DS-0052｜STEP-035 WP-018 实施 · 第 2 轮整改（R2）证据

- 执行者：A13 Python 开发智能体·DS
- 时间：2026-12-26（UTC+08:00）
- 基线：`6dbffa59379a057a484c71f3b00b1cc48bb017e8`（R1 commit，未 amend/rebase）
- 分支：`feat/ds-DS-0042-step-035-wp-018-impl`
- worktree：`C:\Users\s\Doubao\chats\2026-12-22\new-chat\enterprise-agent-team\workspace\ds\A13-python\worktrees\DS-0042`
- 被整改报告：A16 DS-0048（D-R1-A16-01/02/03）、A17 DS-0049（DEFECT-01/04/05）、A18 DS-0050（R1-M-01/R1-L-01）
- 结论先行：**R2-01（正向可覆盖目录+语义黑名单纵深、同义名封堵、误杀消除）、R2-02（重复量词链 ReDoS 结构拒绝）、R2-03（1200 层嵌套显式 TypedError）均已修复；R2-04 全量回归通过。** 新 commit sha 见工作区回执 `deliverables/DS-0042/DS-0042-A13-remediation-r2-receipt.md`。仅工程自检，不宣称 PASS / 验收。

## 1. R2 问题 → 修复 → 验证

| 编号 | 问题 | 修复 | 验证 |
|---|---|---|---|
| **R2-01**（阻断）受保护字段：同义名残余 + 词表误杀 | R1 仍只按开放黑名单判定，且把黑名单套到 `fields` 全部字段：`access_control`/`data_access`/`access_rules`/`data_region`/`max_rpm`/`max_qps`/`max_concurrent`/`concurrency`/`retention_days`/`bud_get`/`b_u_d_g_e_t`/`bud9get`/`schema_ref` 等仍可注册白名单；同时 `system_prompt`/`max_tokens`/`log_level`/`author`/`generate`/`tokenizer`/`driver`/`server`/`whatever` 等被误杀 | **正向白名单为主控**：新增 `PLATFORM_OVERRIDABLE_FIELD_CATALOG`（显式安全字段）与 `PLATFORM_OVERRIDABLE_TOKEN_CATALOG`（安全词根，snake token 全词组合 ≤4 段）；`is_platform_overridable_field(name)` 先过语义黑名单，再要求整名在显式目录或全部 token 在安全词根目录，目录外一律不许可。`overridable_fields` 注册必须通过该目录（否则 ACL_DENIED），override 校验同样要求目录内。**语义黑名单仅作纵深防御**：扩充 access/control/network/entitlement/scopes/login/sso/mfa/rpm/qps/rps/concurrency/concurrent/parallel/throughput/retention/region/residency/geo/zone/class/pii/masking/redaction/anonymize…，`is_protected_field` 增加「去分隔/去数字压平」匹配（bud_get/b_u_d_g_e_t/bud9get/budg_et/bu_dget/bud_ge_t→budget）与旧根名整词/压平匹配（schema_ref 恢复保护）；仅 ≥4 字符关键词做压平包含，避免 ver/rate 等短词误杀 `overlap`。**误杀消除**：从 `validate_schema_issues` 移除对 `fields` 的语义词黑名单检查（仅保留 snake_case 结构校验）；`validate_config_issues` 只拒绝「未在 schema 声明的嵌套受保护键」，schema 显式声明的顶层字段（含 system_prompt 等）可正常作为不可覆盖配置存在；override/白名单仍严格拒绝。 | `tests/unit/test_wp018_r2_remediation.py`（6 例：同义名目录/语义双拒、18 个合法字段注册+配置验证、目录自洽、ReDoS、深嵌套、计时）；`tests/security/test_wp018_r2_security.py`（3 例：A16 12 + A18 15 + A17 12 同义名全 ACL_DENIED、18 合法字段不误杀、ReDoS/深嵌套）；A17 `probe_r1_hunt.py` 重跑：HUNT1 全部 `protected=True`，HUNT2 18 个字段全 `register=OK`，HUNT3 nested 良性/受保护均 `ACL_DENIED`。 |
| **R2-02**（阻断/低）ReDoS 残余 | 顺序重复量词链 `a*a*…b`、`a+a+…b`、`.*.*…x`、`a{1,1000}a{1,1000}…b`、`[a-z]*[a-z]*…x` 绕过 R1 检查（30 字符 3.35s / 40 字符 >20s） | `_pattern_has_dangerous_quantifier` 在 R1 嵌套/分支/相邻/超大重复基础上新增结构化检查：`_read_quantifier` + `_collect_quantified_atoms` 收集每个被量词原子（字符/转义/字符类/分组文本，递归组内内容）；**同一原子在模式内被量词修饰 ≥2 次即拒**（不论 `*`/`+`/`{m,n}`），并限制原子量词数 >8、无界量词数 >4。拒绝发生在 schema 注册阶段，不执行 `re.fullmatch`。合法简单 pattern（`[a-z][a-z0-9_-]*`、`[a-z]+`、`[A-Za-z][A-Za-z0-9 _-]{0,31}`、`[a-z]{1,8}`）继续注册成功。 | `test_r2_repeated_quantifier_atoms_rejected_generally`（A16/A17/A18 全部样例 + `b*b*…c`、`\d+\d+\d+x`、`(?:ab)*(?:ab)*c`、经典嵌套/分支、a{5000}）；`test_r2_redos_rejection_is_constant_time_and_never_retraces`（5 个危险 pattern 注册总耗时 <1s 断言）；security `test_r2_redos_and_deep_nesting_are_typed_denied`。**计时实测**（`time.perf_counter`）：5 个危险 pattern 注册各 0.079–0.257 ms，全部 `MODEL_SCHEMA_INVALID`。A17 HUNT5 重跑：5 个 `dangerous=True`、`register dangerous pattern => MODEL_SCHEMA_INVALID`。 |
| **R2-03**（低）深嵌套 RecursionError | 1200 层嵌套 override 在 `iter_protected_paths` 递归中抛裸 `RecursionError`，非 TypedError | `iter_protected_paths` 改为**显式栈迭代**（无 Python 递归，超过 `MAX_NESTING_DEPTH=16` 不再下探）；新增迭代式 `_exceeds_max_depth`（不递归）；`validate_override_issues` 对超深 override 追加 `not_whitelisted` 问题 → 服务层抛 `ReleaseError(ACL_DENIED)`（含 correlation_id、retryable=False）；`validate_config_issues` 对超深 config 追加 `value` 问题 → `MODEL_SCHEMA_INVALID`；`_config_json_chars` 捕获 `RecursionError` 视为超限（防止 json.dumps 递归异常）。 | `test_r2_deep_nested_override_is_typed_acl_denied_not_recursion_error`（A16 原样：schema fields settings object、whitelist settings、payload 1200 层 `{"settings": …}` → **ReleaseError ACL_DENIED**，retryable=False，correlation_id 非空；超深 base config → ReleaseError MODEL_SCHEMA_INVALID 而非 RecursionError）；security `test_r2_redos_and_deep_nesting_are_typed_denied` 同断言；A17 HUNT5 的 4000 层 deep override → `ACL_DENIED`（非 RAW）。 |
| **R2-04** 回归 | R1 已闭环项不得回退 | 未改 R1 语义（schema_ref 绑定、TypedError、tenant 隔离、Clock、opt_in_agent、report_baseline_result、schema_digest 等）；未改迁移/契约/服务（仅 `config_schema.py` 纯校验层） | 全量重跑见第 3 节：unit 581 / contract 75 / security 93 / integration 110 全绿（R1 全部测试保留通过）。 |

## 2. 平台级正向可覆盖字段目录（定义与理由）

在 `src/industrial_ai/platform/releases/config_schema.py`：

- `PLATFORM_OVERRIDABLE_FIELD_CATALOG`（显式标准可覆盖字段）：
  `name, title, label, description, display_name, tags, mode, steps, settings, safe_setting, runtime, enabled, ratio, threshold, temperature, top_k, top_p, timeout_seconds, retry_count, priority, max_attempts, batch_size, chunk_size, overlap, language, format`
- `PLATFORM_OVERRIDABLE_TOKEN_CATALOG`（可组合成可覆盖字段名的安全词根，snake 全词匹配，最多 4 段）：
  `name, title, label, labels, description, display, mode, step, steps, setting, settings, safe, only, a, b, runtime, enabled, ratio, tag, tags, threshold, temperature, top, k, p, timeout, seconds, retry, count, priority, max, attempt, attempts, batch, size, chunk, overlap, language, format, value, values, option, options, feature, features`
- 判定：`is_platform_overridable_field(name) = not is_protected_field(name) and (normalized in FIELD_CATALOG or (tokens ≤4 and all tokens in TOKEN_CATALOG))`。
- **理由**：
  - 安全规则（权限/版本/数据分级/预算/审计/外部 API/审核/审批/限流/区域/驻留等）属平台强约束，不能由 Agent 局部配置改写；正向目录只收录展示/流程编排/安全无关调参类字段，目录外名字一律不许覆盖（**不管名字像不像规则**，解决同义名黑话绕过）。
  - 语义黑名单/归一化（NFKC、零宽/空白清洗、camelCase 拆词、连字符/点分、去分隔/去数字压平、CJK 词、同义/前后缀/包含）继续作为第二道纵深防御，补齐 A16/A17/A18 候选中 `access/control/rpm/qps/concurrency/region/retention/entitlement/scope/class/pii/masking/redaction/login…` 与 `bud_get/b_u_d_g_e_t/bud9get` 等拆词变体，并恢复 `schema_ref` 整词保护。
  - **字段存在 ≠ 可覆盖**：`fields` 只做结构校验（小写 snake、长度、上限、pattern 安全），普通字段 `system_prompt/max_tokens/log_level/author/generate/tokenizer/driver/server/whatever/feature_gate/index_generation/prompt_template/temperature/top_k` 等可作为**不可覆盖基础配置**声明并参与 schema 校验；它们仍不能进入 `overridable_fields` 或被局部覆盖（除非在正向目录内，如 temperature/top_k）。
  - 嵌套声明：schema 显式声明的顶层受保护名（如 system_prompt）配置值可通过；**未声明的嵌套受保护键**（object/list 内，如 settings.permissions）仍拒绝，避免对象字段夹带规则。

## 3. 改动文件与行数（基于 `6dbffa5`，R2 只改 1 个源文件 + 新增 2 个测试 + 本证据）

| 文件 | + | − |
|---|---:|---:|
| `src/industrial_ai/platform/releases/config_schema.py` | 276 | 28 |
| `tests/unit/test_wp018_r2_remediation.py`（新） | 291 | 0 |
| `tests/security/test_wp018_r2_security.py`（新） | 145 | 0 |
| `evidence/step-035-wp-018-remediation-r2.md`（本证据，新） | 见 `git show --stat` | 0 |

- 未改 `specs/**`、`execution/**`、`PACKAGE_MANIFEST.sha256`、`pyproject.toml`、`uv.lock`、`tests/conftest.py`、迁移、契约、service、pg_store、已有测试（R1 的 14 个基线单测与全部 R1/R2 前测试未改；R2 新增测试 9 例：unit 6 + security 3）。
- 未新增依赖；未 push、未 amend/rebase（`6dbffa5` 之上追加）；未改 A16/A17/A18 他人 worktree/测试。

## 4. 命令与退出码（真实执行，2026-12-26）

环境：Python 3.14.5；PostgreSQL 16.14；Redis 5.0.14.1；隔离 PG `ds0042_wp018_r1`（当前 `0006 (head)`）；Redis db11（未 FLUSH 共享 db，未触碰他人数据）。

| 命令 | 退出码 | 结果 |
|---|---:|---|
| `uv run pytest tests/unit -q`（按派单，不设置集成库环境变量） | 0 | **581 passed**, 1 warning（原 575 + R2 新增 6；0 failed / 0 skipped） |
| `uv run pytest tests/contract -q` | 0 | **75 passed**（0 failed / 0 skipped） |
| `uv run pytest tests/security -q` | 0 | **93 passed**（原 90 + R2 新增 3；0 failed） |
| `INDUSTRIAL_TEST_PG_URL=…/ds0042_wp018_r1 INDUSTRIAL_DATABASE_URL=…/ds0042_wp018_r1 INDUSTRIAL_TEST_REDIS_URL=redis://localhost:6379/11 uv run pytest tests/integration -q -m integration` | 0 | **110 passed**, 1 warning（0 failed；含既有 migration up/down/up 与 WP-018 PG 测试） |
| `uv run ruff check src tests tools migrations` | 0 | `All checks passed!` |
| `uv run mypy` | 0 | `Success: no issues found in 54 source files` |
| `uv run python tools/check_comments.py` | 0 | 注释规范检查 PASS |
| `uv run python tools/check_architecture.py` | 0 | 分层架构检查 PASS |
| `uv run python tools/check_secrets.py` | 0 | 密钥扫描 PASS |
| `uv run python tools/validate_starter.py --self-test` | 0 | Negative fixture checks: 4；Static package PASS（27 modules/156 steps/368 cases/17 gates） |
| `uv run alembic heads` / `current` / `downgrade 0005` / `upgrade head` / `current`（`INDUSTRIAL_DATABASE_URL=…/ds0042_wp018_r1`） | 0 | `0006 (head)` → downgrade 0005 成功 → upgrade head 成功 → `0006 (head)` |
| A17 `probe_r1_hunt.py`（针对整改后代码，`uv run python`） | 0 | HUNT1 全部 `protected=True`；HUNT2 18 个 `register=OK`；HUNT3 nested 良性/受保护均 `ACL_DENIED`；HUNT4 SystemClock forged now `MODEL_SCHEMA_INVALID`；HUNT5 5 个 `dangerous=True`、register dangerous pattern `MODEL_SCHEMA_INVALID`、deep nesting `ACL_DENIED` |
| 计时探针（5 个危险 pattern 调 `register_config_schema`） | 0 | 0.079–0.257 ms/个 → 全部 `MODEL_SCHEMA_INVALID`（不执行回溯） |
| `git diff --check` | 0 | 无空白/行尾问题 |

- 计数：unit 581（575+6）、contract 75、security 93（90+3）、integration 110；R2 新增测试 9 例全部通过；原 R1 测试全部保留通过（R1 575/75/90/110 基线无回退）。
- 未改 A16 的 verify 测试（另一分支）。A16 三个残余复现已在本分支以同断言/同 payload 复刻：`ALL_SYNONYMS` 12 个 → ACL_DENIED；4 个重复量词链 → MODEL_SCHEMA_INVALID；1200 层 `{"settings": …}` → ReleaseError ACL_DENIED；另 A16 nested/safe_setting 语义经脚本核对（safe_setting override 通过、nested 全 ACL_DENIED、普通字段 config 校验通过）。

## 5. 未验证边界 / 遗留

- 仅 A13 工程自检，不宣称 PASS/验收；未写 LEDGER/HANDOFF，未做 A16/A17/A18/A04 独立复验。
- 无真实模型/Provider/外发/客户数据/生产审批；未做生产迁移窗口/备份恢复演练；M09 runtime 仍未接 `pin_for_run`/`resolve_for_run`；无 HTTP/OpenAPI 路由；未写 M01 audit_event。
- 正向可覆盖目录为平台常量（非租户可配置）：新增业务可覆盖字段需评审加入目录；不接受任意租户自定义"可覆盖"名字（安全优先）。
- 正则仍使用 Python `re`（没有引入 RE2 等新依赖）；通过结构化的重复量词/嵌套/分支/相邻/超大重复/量词数量上限与输入长度上限控制，未对 `re` 本身做超时隔离；已拒绝已知 4 类绕过及变体，未声称对所有可能正则语义形式做形式化证明。
- 深嵌套上限 16；超过即 ACL_DENIED/MODEL_SCHEMA_INVALID；未对其它 pydantic/数据库读入的异常深 JSON 做全链路统一（仅 `_config_json_chars` 捕获 RecursionError 与 config 深度检查）。
- 原 R1 未修观察项（OBS-01 旧 digest 不回填、OBS-02 读路径 FOR UPDATE 性能、OBS-03 traffic_key 默认、OBS-04/O-04 CAS opt-in None、OBS-06 审计未写、OBS-08 依赖逐个活检、O-01 authorization_probe 默认 None、O-02/O-03/迁移原地改写等）保持 R1 证据 §5 的说明，本轮未另改。
- 旧 A17/A18/A15 探针脚本（旧无 tenant schema API）未原样复跑；R2 已用自有测试与 A17 HUNT 探针（适配后）及 A16 等价断言验证。

## 6. 自检结论

- R2-01：已修（正向目录主控 + 语义黑名单纵深；A16 12 / A18 15 / A17 12 同义名全部 ACL_DENIED；18 个普通字段可注册并使用，误杀消除；schema_ref 恢复保护；正常安全目录字段仍可覆盖）。
- R2-02：已修（同原子重复量词链结构化拒绝；A16/A17/A18 4 类 + 变体全部注册即 MODEL_SCHEMA_INVALID；计时 0.079–0.257ms/个）。
- R2-03：已修（1200 层嵌套 override → ReleaseError ACL_DENIED，非 RecursionError；超深 base config → ReleaseError MODEL_SCHEMA_INVALID）。
- R2-04：全量回归 unit 581 / contract 75 / security 93 / integration 110 passed，静态门禁全 exit 0，alembic 0006 head up/down/up 成功。
- **自检通过 ≠ PASS / 验收**；最终复核/验收由 A16/A17/A18/A04 判定。
