# STEP-097 技能复审与测试映射

2026-12-30 · gateway_fix · feature/python-step-097 · d305d5d。M19 在原 8aa679a 上增补项目授权和同步递归保护。未变更公共 API、数据库迁移及正式状态。

## DEF-075

- 修复前，受信方法经另一个注册实例转回同一技能，改变子运行或版本后未被拦截。初次执行目录 deliverables/python-skills-20261230/20261230-211529-858，pytest -q --tb=short tests/contract/test_wp049_invocations.py 的 test_dynamic_recursion_across_versions_cannot_reenter 报 DID NOT RAISE DomainError。
- 同步调用按租户、项目、根运行和技能键限定，版本不能绕过递归检查。与静态依赖图共用最大 16 层。ContextVar 使用不可变路径和 finally 清理，允许并发兄弟调用。跨进程委派仍由 M09 校验真实父子关系、意图、租约和预算。
- 追加、发布、停用及重放在原事务核对项目动作及对象权限。执行方法前与返回后都核对项目执行权、批准版本、依赖和受信调用票据。授权降为只读时仍可读取已授权对象，不能借用对象上的更高权限。
- M19 只接受预登记方法，不执行任意脚本。受信端口和执行器在本组为测试夹具，未向真实业务系统发出调用，未声称具备实际生产签核。

## 本地测试

本树 Python 3.14.5、PowerShell 7.7.0。提交后在 python 目录将 PYTHONPATH 设为本树 src。[离线及合同明细](records.xml) 16 项通过，[命令与摘要](results.json) 中 Ruff、格式、mypy、中文注释和架构检查均通过。对应本地原始记录为 deliverables/python-skills-20261230/20261230-211735-405。Starlette TestClient 提示 httpx 弃用，未变更依赖。

主智能体用同一代码提交在专用 PostgreSQL 上运行 0020 迁移后复核上述 16 项和 7 项集成测试，共 23 项通过，零失败和跳过。原始日志及 JUnit 位于 deliverables/python-recovery/097/20261230-211749-053，退出码 0。该次执行包含离线组，不重复计数。

| 案例 | 对应用例及验证点 |
|---|---|
| TC-049-POS | test_unique_frozen_graph、test_fixed_invocation_and_rollback 核对共享子图、两次发布、固定运行、停用和回退 |
| TC-049-NEG | test_reject_ambiguous_inputs 和 test_recursive_chain_and_hidden_conflict 拒绝缺版本、未发布、重复、范围不足、示例不匹配、脚本和递归 |
| TC-049-CONTRACT-1 | test_step097_routes.py 检查 OpenAPI 与旧凭据拒绝，test_invocation_requires_authorized_ticket_before_and_after 证明调用授权失败时不执行或不交付 |
| M19-FUNC | test_private_upgrade_is_hidden_from_other_granted_actor 同项目两身份对比，test_reauthorize_nested_dependency_on_return 分别覆盖子技能升版、非直接引用阻断和执行中撤权，test_parallel_siblings_and_unrelated_roots 验证并发隔离 |
| M19-EDGE | test_dynamic_recursion_across_versions_cannot_reenter、test_dynamic_call_depth_has_a_hard_limit、test_port_failure_never_retries_or_exposes_data 验证递归、深度及失败输出，test_project_action_is_required_for_existing_skills 核对动作降权，test_idempotency_and_real_revocation 核对并发幂等和撤权 |

正式集成需复核 STEP-036、038、044，在候选提交上重跑并核实装配及业务方法批准范围。工程状态以中央台账为准。

## 本次选型

2026-12-30 核对 [CPython 3.14.5 graphlib](https://github.com/python/cpython/blob/v3.14.5/Lib/graphlib.py) 和[对应测试](https://github.com/python/cpython/blob/v3.14.5/Lib/test/test_graphlib.py)、[packaging 25.0](https://github.com/pypa/packaging/releases/tag/25.0) 及 [pluggy 1.6.0 方法登记](https://github.com/pytest-dev/pluggy/blob/1.6.0/src/pluggy/_manager.py)。静态拓扑排序不包含实时审批、用途和运行范围，版本必须精确匹配。继续使用现有固定依赖及受审执行器，动态调用隔离使用标准库 contextvars，不引入新包。
