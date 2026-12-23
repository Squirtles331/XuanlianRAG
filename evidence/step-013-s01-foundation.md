# STEP-013~024 执行证据（S01 工程与质量底座）

## 证据生成时间与环境
- 2026-12-23，d:\project\智能工厂智能问答知识库（Git 6088c96/eecbc6c 基线之上）
- Python 3.14.5（权威虚拟环境 .venv，uv.lock 权威锁 95 包）

## 交付范围（WP-007~WP-012）

### WP-007 工程骨架（STEP-013/014）
- pyproject.toml：工程元数据、14 个直接依赖、dev 依赖组、3 个进程入口
  （industrial-api/worker/scheduler）、ruff/mypy/pytest 配置
- uv.lock 权威锁重建（`uv lock` + `uv sync --locked` 退出码 0，历史部分锁被替换）
- src/industrial_ai 分层骨架：bootstrap（组合根）/contracts/domain/
  infrastructure/interfaces
- settings.py：环境分离（dev/test/evaluation/staging/prod），非 test 环境
  必填项校验 + 生产 fail-closed 双层（缺 database_url/broker_url →
  ValidationError；缺安全配置 → RuntimeError）
- app.py：FastAPI 工厂，/healthz 存活探针、/readyz 真实数据库就绪探针
  （依赖故障 503+稳定 problem 结构，绝不假就绪）；文档入口收缩
- worker.py/scheduler.py：Celery 应用装配（结果后端不使用 broker 状态为真源）
  与 outbox 投递循环

### WP-008 公共契约（STEP-015/016）
- contracts/ids.py（UUID/trace_id/command_id）、errors.py（35 个冻结错误码 +
  DomainError + RFC problem 结构 + 可重试分类）、envelope.py（CommandEnvelope/
  Scope/TypedResult，契约封闭 extra=forbid）、clock.py（SystemClock/FrozenClock）
- domain/shared/result.py（PEP 695 泛型，失败不可静默忽略）

### WP-009 持久化（STEP-017/018）
- models.py：11 张权威表 ORM（task/task_run/step_run/step_attempt/
  runtime_variable/task_event/human_action_request/execution_receipt/
  outbox_event/outbox_delivery/inbox_receipt），冻结唯一索引/公共字段/PEP 649
- uow.py：UnitOfWork 权威事务边界 + RunStateCAS（与冻结状态机决策表一致）
- Alembic：0001（4 张运行时表）+ 0002（7 张辅助表），支持离线 SQL 审查
- **真实 PG 迁移演练（TC-009-INTEGRATION-1 PASS）**：PostgreSQL 16.4 真实实例
  （本机独立安装，非 Docker），upgrade head → downgrade base → upgrade head
  全部退出码 0

### WP-010 队列与投递（STEP-019/020）
- outbox.py：OutboxRelay（lease+fence 领取、至少一次投递、指数退避）、
  InboxReceipt 幂等去重、build_effect_key（不含 attempt_no，同键异参拒绝）、
  payload_hash_of 规范摘要
- queue.py：RedisTransport（真实 Redis 传输）+ MemoryTransport（离线测试）
- **真实 Redis 集成（TC-010-INTEGRATION-1 PASS）**：Redis 5.0.14 真实实例，
  投递/消费/重复去重/broker 不可达退避/Celery 真实消息入队 全部真实执行通过

### WP-011 质量门禁（STEP-021/022）
- tools/check_comments.py：AST+tokenize 中文多行 Docstring 门禁（模块/公开
  对象、伪注释、空占位；冻结工具豁免），违规 fixture 4 类真实负例
- tools/check_architecture.py：分层导入约束（domain 纯净/contracts 无ORM/
  interfaces 不触 infrastructure/infrastructure 不触 interfaces/application）
  + 全包禁 future annotations（PEP 649 约束），负例 fixture 真实拒绝
- tools/check_secrets.py：密钥前缀+赋值型明文扫描（占位符/环境引用豁免）
- tools/expand_docstrings.py：门禁配套维护工具（签名推导扩写）
- tests/unit/test_gates.py：每道门禁正例（真实代码库通过）+ 反例（fixture
  非零退出+点名违规）真实子进程验证
- .github/workflows/ci.yml：quality（锁定安装/ruff/format/mypy/三道门禁/
  离线测试）+ integration（真实 PG/Redis services）双作业

### WP-012 可观测性（STEP-023/024）
- bootstrap/logging.py：JSON 单行结构化日志（UTC ts/logger/trace_id/fields）+
  敏感字段递归脱敏（password/secret/token/authorization/api_key/credential）
- infrastructure/metrics.py：OTel API 计数器封装（outbox delivered/failed，
  低基数维度，no-op 提供器安全）
- docker-compose.dev.yml：本地依赖编排（PG/Redis/Qdrant，无密钥）
- bootstrap/app.py /readyz 就绪探针 + worker/scheduler 入口（WP-007 交付）

## 真实执行结果（最终全量复跑）

### 离线测试
```
uv run pytest tests/unit -q
38 passed, 1 warning（starlette TestClient 观察项，已在 pyproject 登记跟踪）
退出码 0
```

### 真实容器集成测试
```
uv run pytest tests/integration -q -m integration
8 passed, 0 failed（真实 PostgreSQL 16.4 + 真实 Redis 5.0.14）
退出码 0
```

### 静态检查与门禁（全部退出码 0）
```
uv run ruff check src tests tools      → All checks passed!
uv run mypy                            → Success: no issues found in 24 source files
python tools/check_comments.py         → 注释规范检查 PASS
python tools/check_architecture.py     → 分层架构检查 PASS
python tools/check_secrets.py          → 密钥扫描 PASS
python tools/validate_starter.py --self-test → 仅规格静态校验通过（冻结哈希完好）
```

## 过程中真实发现并整改的缺陷（详见 execution/DEFECTS.md）
- DEF-004：ruff format 重排冻结校验工具导致 manifest 哈希漂移；叠加 git
  行尾归一化（autocrlf）使"提交 blob 与 manifest 记录的工作区字节"在跨
  checkout 后不一致。整改：恢复冻结文件 + ruff extend-exclude +
  .gitattributes（-text 禁归一化）+ manifest 以当前工作区字节刷新；负例
  （hash 不符被校验器真实检出，退出码 1）与复测（PASS）均留档。
- 真实 PG 暴露的无 relationship 表字母序插入 FK 违反（sqlite 不强制 FK 掩盖），
  enqueue 显式 flush 修复（集成测试捕获，单元测试不可见——真实环境价值实证）
- 同事务 inbox 回执可见性（consume_dedup 补 flush）
- test 环境默认值未接线/内存库 StaticPool/UUID 类型严格性等 6 项实现缺陷，
  全部以测试失败→修复→复测闭环记录
