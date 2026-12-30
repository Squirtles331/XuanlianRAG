# Python 知识库与多智能体服务

[返回平台首页](../README.md) · [模块规格](../specs/modules/) · [当前交接](../execution/HANDOFF.md) · [三端接口约定](../docs/architecture/api-contract-kb.md)

Python 服务使用 FastAPI 和 Celery，27 个逻辑模块共享一个工程和一份 [uv.lock](uv.lock)。[源码](src/industrial_ai/) 包含 API、工作进程与调度入口。[迁移](migrations/) 与 [alembic.ini](alembic.ini) 共同管理数据库版本。

## 启动与配置

下列命令均在仓库的 `python/` 目录运行。使用 Python 3.14 和 uv，首次同步会在本目录建立 `.venv/`。IDE 请选择这个虚拟环境，将工作目录设为 `python/`。

```sh
uv sync --locked --python 3.14
uv run --locked pytest tests/unit/test_health.py -q
uv run --locked uvicorn industrial_ai.bootstrap.app:create_app --factory --host 127.0.0.1 --port 8000 --no-access-log
```

默认测试环境使用内存 SQLite 和内存消息代理。访问 [存活探针](http://127.0.0.1:8000/healthz) 和 [数据库就绪探针](http://127.0.0.1:8000/readyz) 检查启动结果。

[配置入口](src/industrial_ai/bootstrap/settings.py) 优先读取进程环境变量，也可读取工作目录的 `.env`。在本目录启动时不会自动加载仓库根的 `.env`。沿用旧的本机配置时，可在确认配置用途后用 `uv run --env-file ../.env` 显式加载。保持凭据和私有登记在版本控制之外。

- `INDUSTRIAL_ENVIRONMENT` 默认值为 `test`。其他环境必须显式提供 `INDUSTRIAL_DATABASE_URL` 和 `INDUSTRIAL_BROKER_URL`。
- 本机知识库联调需要 Windows。按[开发约定](../docs/adr/ADR-KB-0208-workspace.md)准备受限的临时委派登记，在进程环境中设置 `INDUSTRIAL_ENVIRONMENT=dev`、`KB_DEV_ENABLED=true` 和本机绝对路径 `KB_DEV_REGISTRY_PATH`。仅绑定回环地址，使用单进程且关闭热重载。
- [Java BFF](../java/README.md) 单独管理浏览器凭据及其到 Python 的委派。两端按同一主体和有效期核对，缺少登记时保持开发功能关闭。

## 开发验证

仓库级工具读取根目录的规格、执行台账和历史证据。工程级工具在本目录读取 Python 源码和依赖锁。

```sh
uv run --locked python ../tools/validate_starter.py --self-test
uv run --locked python ../tools/check_evidence.py
uv run --locked ruff check --config pyproject.toml src tests tools migrations ../tools
uv run --locked ruff format --check --config pyproject.toml src tests tools migrations ../tools
uv run --locked mypy
uv run --locked python tools/check_comments.py
uv run --locked python tools/check_architecture.py
uv run --locked python tools/check_secrets.py
uv run --locked pytest -q
uv build --wheel
```

默认 pytest 选择离线测试。独立运行完整 Windows 回环测试和数据库集成测试时，请按 [CI 分组](../.github/workflows/ci.yml) 与[交接说明](../execution/HANDOFF.md)准备环境。迁移与集成测试只能指向独占、可清空的测试实例。确保 `INDUSTRIAL_DATABASE_URL` 与 `INDUSTRIAL_TEST_PG_URL` 指向同一个测试库，`INDUSTRIAL_TEST_REDIS_URL` 指向专用 Redis。避免加载常用开发环境的连接配置。
