# S01 最终门禁复测证据（STEP-024 验证补充）

## 终验时间
- 2026-12-23（全部 50 项测试 + 8 项门禁命令真实执行）

## 最终全量结果（命令与退出码）
```
uv run pytest tests/unit -q                          → 38 passed        退出码 0
uv run pytest tests/integration -q -m integration    → 12 passed        退出码 0
  （含 TC-012-INTEGRATION-1 可观测性 4 项：依赖降级 503 problem、
    日志敏感字段脱敏、队列探针、pg_terminate_backend 连接恢复）
uv run ruff check src tests tools                    → All checks passed!  退出码 0
uv run ruff format --check src tests tools           → 50 files already formatted 退出码 0
uv run mypy                                          → no issues in 24 source files 退出码 0
python tools/check_comments.py                       → 注释规范检查 PASS   退出码 0
python tools/check_architecture.py                   → 分层架构检查 PASS   退出码 0
python tools/check_secrets.py                        → 密钥扫描 PASS       退出码 0
python tools/validate_starter.py --self-test         → 仅规格静态校验通过  退出码 0
```
唯一 warning：starlette TestClient httpx→httpx2 弃用告警（S00 已登记观察项，
pyproject filterwarnings 注释跟踪）。

## 测试轨标记完备性
- tests/unit/*.py 全部携带 `pytestmark = pytest.mark.unit`
- tests/integration/*.py 全部携带 `pytestmark = pytest.mark.integration`
- 默认 pytest 运行（addopts `-m 'not integration'`）仅执行离线轨，
  与 CI quality/integration 双作业口径一致

## 阶段收尾状态
- LEDGER：STEP-013~024 全部 ENGINEERING_PASS；TC-007~012 共 15 Case PASS；G-S01-E PASS
- HANDOFF：已更新至 S01 完成状态（S02 入口：STEP-025）
