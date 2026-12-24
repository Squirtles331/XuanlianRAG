# KB-0001｜STEP-025 静态门禁整改与迁移断言修复

A13 自检通过，待独立复核。第 1 轮整改后，指定的 8 项门禁与 Alembic 前置命令退出码均为 0。
本记录仅覆盖 S02/WP-013 前置整改及相关回归，不能代替 WP-013 的逐 Case 验证或 A04 验收。

## 执行环境与范围

- 执行者 A13；Windows x64，2026-12-24 19:04:53–19:10:44（UTC+08:00，基线至复测后版本核对）。
- 分支 `feat/kb-KB-0001-s02-static-gate`，基线 `aec7861361a92a4e4d088014b5efc3f612fe390b`。本报告与代码同提交；用 `git log -1 --format=%H -- evidence/step-025-s02-static-gate-remediation.md` 定位提交。
- 代码差异 SHA-256（本机 `git diff HEAD -- src tests tools` 提交前输出）：`dbbf74068100b9840b8ff15d4341087d0fb89d2157137465e7a6620b699fe02d`。
- 冻结清单文件 SHA-256：`7DA63492431AF735B878ED8EA4150827976FD4AE432B9B18FD6BC60AAB27E759`。
- Python 3.14.5、uv 0.11.20、Ruff 0.17.8、mypy 2.5.0、pytest 9.2.0、Alembic 1.20.1、SQLAlchemy 2.1.10、psycopg 3.3.10、redis 客户端 8.2.1。
- 本机 PostgreSQL 16.14 测试库 s01_migration_test（5432），Redis 测试库 0（6379）。`INDUSTRIAL_TEST_PG_URL`、`INDUSTRIAL_DATABASE_URL` 指向同一测试库，`INDUSTRIAL_TEST_REDIS_URL` 指向测试 Redis。仅使用项目测试数据，清表、清队列和降级均由现有用例执行。
- 开工已有 uv.lock 差异：93 个包名称和版本、制品哈希及依赖关系相同，仅索引镜像、制品地址与文件大小/上传时间元数据不同。pyproject.toml 无差异；`uv pip check` 返回 0。按任务说明执行 `git checkout -- uv.lock`，复测设 `UV_NO_SYNC=1`、`PYTHONUTF8=1`，使用既有虚拟环境并避免镜像重写。没有变更依赖、迁移脚本、配置或冻结文件。

## 实测对比

| 命令 | 整改前 | 退出码 | 整改后 | 退出码 |
|---|---|---:|---|---:|
| `uv run ruff check src tests tools` | 23 条错误 | 1 | 0 错误 | 0 |
| `uv run mypy` | 3 文件 7 错误 / 扫描 40 文件 | 1 | 40 文件 0 错误 | 0 |
| `uv run pytest tests/unit -q` | 99 通过，1 警告，10.50s | 0 | 99 通过，1 警告，7.37s | 0 |
| `uv run alembic upgrade head` | 成功，已在 head | 0 | 成功，已在 head | 0 |
| `uv run pytest tests/integration -q -m integration` | 17 通过，1 失败，1 警告，32.84s | 1 | 18 通过，1 警告，33.37s | 0 |
| `uv run python tools/check_comments.py` | PASS | 0 | PASS | 0 |
| `uv run python tools/check_architecture.py` | PASS | 0 | PASS | 0 |
| `uv run python tools/check_secrets.py` | PASS | 0 | PASS | 0 |
| `uv run python tools/validate_starter.py --self-test` | PASS，4 负例 | 0 | PASS，4 负例 | 0 |

原基线与实测一致。首次核查到测试清理操作时先运行了 Alembic 前置命令（0）、`uv run pytest tests/integration -q -m integration --collect-only`（18 项，0）及 `uv run pytest tests/integration/test_s02_platform.py -q -m integration`（6 通过，0）。明确测试边界后，暂存本轮补丁并反向应用，核对仅余原有锁文件差异，再执行表中完整集成基线。重新应用补丁后全量复测。两次均先 upgrade head 再执行完整集成命令，无跳过、无 xfail。

## 文件与原因

| 路径 | 变更 |
|---|---|
| src/industrial_ai/platform/model_gateway/adapter.py | 拆分 execute 的参数与返回说明，保留调用及重试边界。 |
| src/industrial_ai/platform/model_gateway/gateway.py | 使用已有 ProviderAdapter 协议声明 execute；将 _record_cost 返回类型改为实际返回的 ModelResponse；折行治理端口说明。 |
| src/industrial_ai/platform/releases/service.py | 合并 CAS 版本比较的两层条件，保留短路顺序和冲突异常；折行中文说明。 |
| src/industrial_ai/platform/resources/budget.py | 收据索引按实际字符串幂等键声明，重复回执改用 get(key, receipt)，保留缺省返回值；拆分长文档行。 |
| src/industrial_ai/platform/security/acl.py | 将 allowed_actions 标为 set[Action]，保持授权求交逻辑。 |
| tests/integration/test_s02_platform.py | 两个重复写入用例只接受 IntegrityError，并检查对应唯一索引名；移除无用赋值但保留 JSON 解析；直接引用 DomainError。 |
| tests/integration/test_pg_persistence.py | 迁移后独立读取脚本目录的唯一 head，与真实库单行版本精确比较。 |
| tools/_fix_s02_static.py | 仅拆分五处过长字符串；折行前后 AST 相同，未执行该历史修复脚本。 |
| evidence/step-025-s02-static-gate-remediation.md | 固化命令、退出码、失败差异和复测结果。 |

## 缺陷与复测

- KB-0001 / 静态：Ruff 的 E501 ×18、SIM102 ×1、SIM401 ×1、B017 ×2、F841 ×1 全部消除。mypy 的 7 个问题分布在预算收据键类型（2）、动作集合类型（1）、网关适配器和返回值（4）。收紧的数据库断言分别核对 ux_revocation_jti 和 ux_usage_receipt_key，其他异常或不相关的约束冲突会失败。
- KB-0001 / TC-009-INTEGRATION-1：唯一失败项为 `tests/integration/test_pg_persistence.py::test_pg_migration_upgrade_downgrade_upgrade`。真实升级、降级至 base、再升级后，数据库为 0003，旧断言仍要求 0002。现以同一配置的 `ScriptDirectory.from_config(cfg).get_current_head()` 取得独立期望，拒绝空 head，多 head 由 Alembic 抛错。保留数据库 `scalar_one()`、严格相等及六张表断言。若迁移漏执行或版本不一致仍会失败。实测前后只读核对均为 `{'head': '0003', 'version': '0003'}`，完整集成复测通过。
- S02 回归涉及 TC-013/015/017/018 对应集成测试；完整结果以 pytest 实际数量为准，不据此批量修改用例状态。

## 残余风险与台账建议

指定范围无未解决红项。两组 pytest 均各有 1 条 FastAPI/Starlette TestClient 使用 httpx 的弃用警告，未改依赖或告警配置。集成复跑必须使用隔离测试库，现有用例会清理测试数据、清空 Redis 0、断开测试库其他连接并演练迁移。唯一索引若改名，相关断言需随契约复核。多 head 项目需先明确分支迁移策略。

未验证：完整 WP-013 安全专项、IN01 真实 E2E、外部模型、覆盖率、SBOM、发布与生产验收。G-S02-E 未作判定。未修改 LEDGER、HANDOFF 或任何 Case 状态。建议由 A04 复核后，A01/A02 按下表处理；下列新增证据均为 `evidence/step-025-s02-static-gate-remediation.md`，commit 取本文件所在提交。

| STEP | 建议 state | 证据用途 |
|---|---|---|
| STEP-018 | ENGINEERING_PASS（维持） | 保留原 evidence/step-013-s01-foundation.md，追加本次迁移回归，注明旧固定版本断言已失效。 |
| STEP-025 | IN_PROGRESS | 本报告证明静态前置整改和相关回归；完整实施清单及工程审查齐备后再判定 ENGINEERING_PASS。 |
| STEP-026 | NOT_STARTED（维持） | 本报告仅作回归参考；逐项验证 TC-013 所需工程 Case 后另附证据，IN01 不足时真实轨单独标记。 |

STEP-016、018、022、024 在现有 LEDGER 均为 ENGINEERING_PASS，前置证据为 evidence/step-013-s01-foundation.md。其他 STEP 不因本次静态修正变更状态。

## 脱敏命令输出摘录

基线 Ruff 定位与 mypy 报错：

```text
E501 src\industrial_ai\platform\model_gateway\adapter.py:70:89
E501 src\industrial_ai\platform\model_gateway\gateway.py:49:79
E501 src\industrial_ai\platform\model_gateway\gateway.py:60:79
E501 src\industrial_ai\platform\releases\service.py:124:79
E501 src\industrial_ai\platform\releases\service.py:144:75
SIM102 src\industrial_ai\platform\releases\service.py:263:9
E501 src\industrial_ai\platform\releases\service.py:287:93
E501 src\industrial_ai\platform\releases\service.py:303:75
E501 src\industrial_ai\platform\releases\service.py:315:75
E501 src\industrial_ai\platform\releases\service.py:331:96
E501 src\industrial_ai\platform\resources\budget.py:62:91
SIM401 src\industrial_ai\platform\resources\budget.py:160:24
E501 src\industrial_ai\platform\resources\budget.py:178:77
E501 src\industrial_ai\platform\resources\budget.py:205:77
B017 tests\integration\test_s02_platform.py:77:10
B017 tests\integration\test_s02_platform.py:138:10
F841 tests\integration\test_s02_platform.py:157:9
E501 tests\integration\test_s02_platform.py:235:101
E501 tools\_fix_s02_static.py:69:101
E501 tools\_fix_s02_static.py:70:101
E501 tools\_fix_s02_static.py:78:101
E501 tools\_fix_s02_static.py:79:101
E501 tools\_fix_s02_static.py:92:101
Found 23 errors.
src\industrial_ai\platform\resources\budget.py:160: error: Invalid index type "str" for "dict[UUID, UsageReceipt]"; expected type "UUID"  [index]
src\industrial_ai\platform\resources\budget.py:171: error: Invalid index type "str" for "dict[UUID, UsageReceipt]"; expected type "UUID"  [index]
src\industrial_ai\platform\security\acl.py:114: error: Need type annotation for "allowed_actions" (hint: "allowed_actions: set[<type>] = ...")  [var-annotated]
src\industrial_ai\platform\model_gateway\gateway.py:129: error: "object" has no attribute "execute"  [attr-defined]
src\industrial_ai\platform\model_gateway\gateway.py:131: error: "_record_cost" of "ModelGateway" does not return a value (it only ever returns None)  [func-returns-value]
src\industrial_ai\platform\model_gateway\gateway.py:131: error: Incompatible types in assignment (expression has type "None", variable has type "ModelResponse")  [assignment]
src\industrial_ai\platform\model_gateway\gateway.py:229: error: No return value expected  [return-value]
Found 7 errors in 3 files (checked 40 source files)
```

基线 pytest 摘录（中文终端编码异常处省略，保留首个差异）：

```text
99 passed, 1 warning in 10.50s
E       AssertionError: assert '0003' == '0002'
tests\integration\test_pg_persistence.py:107: AssertionError
FAILED tests/integration/test_pg_persistence.py::test_pg_migration_upgrade_downgrade_upgrade
1 failed, 17 passed, 1 warning in 32.84s
```

复测输出（命令与退出码见上表）：

```text
> uv run ruff check src tests tools
All checks passed!

> uv run mypy
Success: no issues found in 40 source files

> uv run pytest tests/unit -q
........................................................................ [ 72%]
...........................                                              [100%]
============================== warnings summary ===============================
.venv\Lib\site-packages\fastapi\testclient.py:1
  <worktree>\.venv\Lib\site-packages\fastapi\testclient.py:1: StarletteDeprecationWarning: Using `httpx` with `starlette.testclient` is deprecated; install `httpx2` instead.
    from starlette.testclient import TestClient as TestClient  # noqa

-- Docs: https://docs.pytest.org/en/stable/how-to/capture-warnings.html
99 passed, 1 warning in 7.37s

> uv run alembic upgrade head
INFO  [alembic.runtime.migration] Context impl PostgresqlImpl.
INFO  [alembic.runtime.migration] Will assume transactional DDL.

> uv run pytest tests/integration -q -m integration
..................                                                       [100%]
============================== warnings summary ===============================
tests/integration/test_observability.py::test_dependency_degradation_readyz_problem
  <worktree>\.venv\Lib\site-packages\fastapi\testclient.py:1: StarletteDeprecationWarning: Using `httpx` with `starlette.testclient` is deprecated; install `httpx2` instead.
    from starlette.testclient import TestClient as TestClient  # noqa

-- Docs: https://docs.pytest.org/en/stable/how-to/capture-warnings.html
18 passed, 1 warning in 33.37s

> uv run python tools/check_comments.py
注释规范检查 PASS（模块/公开对象多行中文 Docstring，无伪注释/占位）

> uv run python tools/check_architecture.py
分层架构检查 PASS（domain 纯净/contracts 无ORM/interfaces 不触infra/infrastructure 不触interfaces/全包 PEP649）

> uv run python tools/check_secrets.py
密钥扫描 PASS（未发现硬编码密钥；secret 均经外部注入引用）

> uv run python tools/validate_starter.py --self-test
Negative fixture checks: 4
Static package PASS | modules=27 | phases=13 | work_packages=78 | steps=156 | requirements=150 | cases=368 | gates=17
仅规格静态校验通过；未执行产品代码、真实模型、真实业务和生产验收。
```
