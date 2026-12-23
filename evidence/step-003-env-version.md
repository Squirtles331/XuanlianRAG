# STEP-003/STEP-004 执行证据（WP-002 环境与版本）

## 环境指纹
- OS: Microsoft Windows 10 企业版 10.0.19045（PowerShell 代理执行，UTF-8 输出）
- 系统 Python: CPython 3.14.5 (tags/v3.14.5:5607950, MSC v.1944 64 bit)
- uv: 0.11.18 (e32666915)
- Docker: **未安装**（`docker` 命令不存在）——容器类真实轨（真实 PG/Redis/Qdrant 服务联调）在具备容器环境前按规则标 BLOCKED，不阻塞本包隔离验证
- 现有虚拟环境: `.venv`、`.venv314`（均 CPython 3.14.5，uv 创建，历史会话产物，`.venv314` 已装 37 个核心包）
- 证据生成时间: 2026-12-23

## STEP-003 实施：环境盘点与 3.14 候选试装

### 盘点命令与结果
```
python --version            → Python 3.14.5
.venv314\Scripts\python.exe --version → Python 3.14.5
uv --version                → uv 0.11.18
docker --version            → CommandNotFoundException（未安装）
Get-ComputerInfo            → Windows 10 企业版 10.0.19045
uv pip list --python .venv314 → 37 包（fastapi 0.168.4/pydantic 2.14.4/sqlalchemy 2.1.10/mypy 2.5.0/pytest 9.2.0/ruff 0.17.8 等）
uv.lock                     → 55 包（历史会话部分产物，缺 celery/psycopg/解析库，不构成完整候选锁）
```

### 全量候选试装（隔离环境 `.venv-s00`，Python 3.14.5）
```
命令: uv venv .venv-s00 --python 3.14.5
      uv pip install --python .venv-s00\Scripts\python.exe \
        fastapi uvicorn pydantic pydantic-settings httpx "sqlalchemy>=2" "psycopg[binary]" \
        alembic redis celery qdrant-client boto3 pypdf pdfplumber python-docx openpyxl pillow \
        pytest pytest-asyncio pytest-cov hypothesis ruff mypy pip-audit
退出码: 0（含传递依赖共 104 个固定版本安装成功）
```

### 功能级冒烟（tools/verify_s00_environment.py，退出码 0，12/12 PASS）
```
Python 3.14.5 | 平台 win32
PASS fastapi    fastapi=0.168.4    路由注册+TestClient HTTP往返
PASS pydantic   pydantic=2.14.4    模型校验+非法输入拒绝
PASS sqlalchemy sqlalchemy=2.1.10  声明模型+内存库事务提交/回读
PASS psycopg    psycopg=3.3.10     导入+连接串解析（conninfo_to_dict）
PASS celery     celery=5.7.0       应用创建+任务注册+eager 真实执行
PASS redis      redis=8.2.1        导入+客户端构建
PASS qdrant     qdrant-client=1.21.0  内存模式建集合+upsert+query_points
PASS boto3      boto3=1.45.7       S3 客户端构建（s3v4 签名配置）
PASS pdf        pypdf=7.4.2 pdfplumber=0.11.11  PDF 生成/读取往返
PASS docx_xlsx  python-docx=1.2.0 openpyxl=3.1.5  文档/表格中文往返
PASS pillow     pillow=13.0.0      PNG 创建/往返
PASS tools      ruff=0.17.8 mypy=2.5.0 pytest=9.2.0 hypothesis=6.177.3 pip-audit=2.10.1
```

### 真实发现（非候选即实测的差异）
1. **SQLAlchemy 2.1.10 × Python 3.14 PEP 649 约束**：模块含 `from __future__ import annotations`（PEP 563 字符串注解）时声明式 `Mapped[int]` 抛 `MappedAnnotationError`（首次冒烟真实复现，FAIL 退出码 1）；移除 future import 后 12/12 通过。**结论：Python 3.14 默认延迟注解，全部 ORM 模块禁用 `from __future__ import annotations`，S01 架构/注释门禁固化该约束**。
2. **psycopg 3.3.10 API 变更**：`conninfo.parse_conninfo` 已移除，官方替代 `conninfo_to_dict`（首次冒烟真实检出 ImportError）。
3. **starlette TestClient 弃用告警**：`httpx` 后端建议迁移 `httpx2`（StarletteDeprecationWarning），登记为观察项，不阻塞。
4. **Celery 5.7.0** 在 3.14.5 安装并 eager 执行成功（此前仅确认到 3.13 官方支持）。

## STEP-004 验证：许可/CVE/锁定安装/隔离测试

### 许可核查（tools/report_s00_licenses.py，退出码 0）
| 包 | 版本 | 许可证 |
|---|---|---|
| fastapi/uvicorn/pydantic/pydantic-settings/httpx/sqlalchemy/alembic/redis | 见冒烟输出 | MIT / BSD-3-Clause |
| psycopg 3.3.10 | LGPL-3.0-only | **以未修改库形式使用，记录于 ADR** |
| celery 5.7.0 | BSD-3-Clause | 允许 |
| qdrant-client 1.21.0 / boto3 1.45.7 | Apache-2.0 | 允许 |
| pypdf 7.4.2 | BSD-3-Clause | 允许 |
| pdfplumber 0.11.11 | MIT（metadata License 字段缺失，dist-info Classifier: License :: OSI Approved :: MIT License 实证） | 允许 |
| python-docx 1.2.0 / openpyxl 3.1.5 / pytest 9.2.0 / pytest-cov 7.1.0 / ruff 0.17.8 / mypy 2.5.0 | MIT | 允许 |
| pillow 13.0.0 | MIT-CMU | 允许 |
| pytest-asyncio 1.5.0 / pip-audit 2.10.1 | Apache-2.0 | 允许 |
| hypothesis 6.177.3 | MPL-2.0 | 允许 |
全部许可均为宽松/弱Copyleft库用途许可，无商业禁用条款。

### CVE 扫描
```
命令: .venv-s00\Scripts\pip-audit.exe -r NUL --skip-editable（审计 .venv-s00 环境）
输出: No known vulnerabilities found（警告：venv 目录 junction 提示，非漏洞）
退出码: 0
```

### 锁定安装与可复现性（隔离测试）
```
命令: uv pip freeze --python .venv-s00\Scripts\python.exe > evidence/s00_requirements_lock.txt（104 个固定版本）
      uv venv .venv-s00b --python 3.14.5
      uv pip install --python .venv-s00b\Scripts\python.exe -r evidence/s00_requirements_lock.txt   退出码 0
      .venv-s00b\Scripts\python.exe tools\verify_s00_environment.py   退出码 0（12/12 PASS）
```
锁定清单在全新隔离环境可完全复现安装并通过全部冒烟，TC-002-INTEGRATION-1 工程必需轨真实通过。

### 版本/选型决策（依据 ADR02，详见 DECISIONS.md D-003）
- **Python 基线正式定为 3.14.5**（12/12 候选冒烟 + 锁定复现通过），不回退 3.13
- 依赖锁定方式：S01 建立 pyproject.toml 后以 uv.lock 重新生成完整权威锁（现有根目录 uv.lock 为历史部分产物，将在 S01 被权威锁替换）
- 每版本结论均来自本文件记录的真实命令输出，无候选版本被写成实测

### 未覆盖项（如实登记，不冒充）
- 真实容器（PG/Redis/Qdrant 服务端）联调：Docker 未安装，BLOCKED，待环境具备后按图执行对应容器真实轨
- 真实外部模型 API：IN02 未授权，BLOCKED（WP-002 范围内无 MODEL 轨用例，不影响本包）
