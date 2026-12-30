# S02 前置复审与测试复核

2026-12-30 · gateway_fix · 版本 53f7113，包含 7250bfa、8edc438 和 1fc1901。仅对本次执行给出结果，正式状态由集成方按当前提交的集中证据更新。

[离线及安全合同明细](records.xml) 633 项通过，[实际回环 HTTP 明细](http.xml) 13 项通过。两组均无失败或跳过。Ruff、格式、架构、中文注释、mypy 均成功。[时间、环境、命令、退出码和原始日志摘要](results.json) 对应工作树 python 目录，指定本树 src 为 PYTHONPATH。pytest 的 addopts 赋值为单个参数。原始材料保存在主工作区 deliverables/python-gateway-20261230/20261230-211210-999，JUnit 归档对机器名脱敏。

## STEP-031、033、035 代码复审

- M03 校验调用画像、授权和预算后提交 HTTP，使用统一 SecretProvider 和 M02 预留。复核 ce50502 后计费画像及回退，结构化输出 1fc1901 的截断处理和 8edc438 的内部 JSON 检查。本轮修复外层 HTTP 和 SSE，拒绝重复字段、错误类型及超大整数。流式长度截断保留部分完成标志，已知用量结算一次，未知时进入待对账，首输出后禁止换模型。
- Embedding 和 Reranker 继续按原有空间、维度、索引、能力、价格修订和费用合同复核。非对话非法响应沿用 WP-017 释放预占的既有规则。仅在允许降级时使用已有 RRF 分数。
- 以搬迁前 6e3139e 的 src/industrial_ai/platform/releases 对比，新增的 resolve_dependencies 只复核直接项和主清单的审批到期。现由同一个 ReleaseService._collect_closure 以可信时钟检查已发布主清单和所有传递依赖。数据库结构和依赖锁无变化。

## 验证案例映射

| 案例 | 证据定位及结论 |
|---|---|
| TC-016-POS | WP016 unit 147 项中 invoke_success_full_lifecycle、stream_happy_path、fallback 等验证路由、密钥、预留与结算，HTTP 实际往返及 SSE 成功 |
| TC-016-NEG | WP016 unit 中 401/403、429、5xx、断流、超窗、JSON 及新增 test_stream_length_cannot_become_structured_success 等，均通过 |
| TC-016-SECURITY-2 | WP016 security 17 项及合同 18 项，假冒主体、无授权、重定向、凭据和原文脱敏、治理缺失。实际回环 test_real_http_stream_rejects_unsafe_finish 覆盖重复终止原因及截断，均通过 |
| TC-017-POS、TC-017-NEG | WP017 unit 177 项，test_tc017_pos_* 验证批量、顺序、元信息、重排，test_tc017_neg_* 覆盖空间维度、非法索引、重试、降级，均通过 |
| M03-FUNC | WP017 contract 37 项，test_m03_func_* 验证协议、载荷、价格、冻结合同及结构化结果，结合 WP016 画像、流式及路由用例通过 |
| M03-EDGE | WP017 security 27 项，test_m03_edge_* 验证配额、429/401、主备失败、费用未知及原文保护，结合 WP016 回环测试通过。真实模型效果独立记录 |
| TC-017-INTEGRATION-2 | 集中复测核实 integration/test_wp017_integration.py、test_wp017_verify_integration.py，覆盖 PG 价格固定、重复结算、空间不匹配和回退。本报告不替代集成证据 |
| TC-018-POS、TC-018-NEG | WP018 unit 87 项，test_tc018_pos_* 和 test_tc018_neg_* 覆盖配置版本、审批、生效、暂停、灰度、回滚、CAS、失效拒绝，新增 test_transitive_approval_deadline 3 项均通过 |
| M04-FUNC | WP018 contract 15 项，test_m04_func_* 验证绑定、闭包、哈希、能力、生命周期、独立影响及在途授权，均通过 |
| TC-018-SECURITY-2、M04-EDGE | WP018 security 108 项含 test_m04_edge_*，缺失、环、版本不兼容、过期、撤销、在途固定、共享订阅及正则边界均通过 |
| TC-018-INTEGRATION-1 | 集中复测核实 integration/test_wp018_*，检查真实 PG/Redis、CAS、撤权、审批、原子审计，尤其是新增 test_resolve_direct_dependency_requires_transitive_approval |
| TC-016-MODEL-1、TC-017-MODEL-1 | IN02 未获批准，BLOCKED。实际回环及虚构输入不作真实 API 效果证据 |

## 整改与复现

1. DEF-066、067 初次执行目录 20261230-210638-547。pytest -q --tb=short tests/unit/test_wp016_stream.py tests/unit/test_wp016_verify_gateway.py -k "length_cannot or malformed_envelope or ambiguous_http" 产生 15 项失败，首个反例误报 done。修复后 20261230-210747-793 曾有两项 WP017 释放断言失败。限制对话待对账的作用范围后在 7250bfa 复测通过，原断言均保留。
2. DEF-073 初次执行目录 20261230-211131-048。pytest -q tests/unit/test_wp018_release_core.py -k transitive_approval_deadline 产生 3 项 DID NOT RAISE。53f7113 完整闭包复核后全部通过。
3. 正式整合时需要对同一候选提交重跑集成和受影响的业务运行链，PG 回执和 Redis 只认可集中报告。未使用 Docker 或收费 API。

## 2026-12-30 选型

WP016–017 查看 [CPython 3.14.5 JSON 解码](https://github.com/python/cpython/blob/v3.14.5/Lib/json/decoder.py)、[解码测试](https://github.com/python/cpython/blob/v3.14.5/Lib/test/test_json/test_decode.py)、[HTTPX 0.28.1 响应源码](https://github.com/encode/httpx/blob/0.28.1/httpx/_models.py) 和 [发布记录](https://github.com/encode/httpx/releases/tag/0.28.1)。沿用已锁定 HTTPX 和标准库 object_pairs_hook。WP018 查看 [SQLAlchemy 发布记录](https://github.com/sqlalchemy/sqlalchemy/releases) 与 [2.0.44 事务接口](https://github.com/sqlalchemy/sqlalchemy/blob/rel_2_0_44/lib/sqlalchemy/engine/base.py)。沿用现有版本、发布事务和可注入时钟，无需新增依赖。
