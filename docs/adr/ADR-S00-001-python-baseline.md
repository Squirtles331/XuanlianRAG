# ADR-S00-001：Python 3.14.5 基线确认与依赖选型实测

- 状态：已接受（依据 STEP-003/STEP-004 真实实测证据）
- 日期：2026-12-23
- 关联：specs/02_ARCHITECTURE.md ADR02、ADR09；EXECUTION_GRAPH.json WP-002
- 证据：evidence/step-003-env-version.md、evidence/s00_requirements_lock.txt

## 决策

1. **Python 3.14.5 为正式研发基线**，不回退 3.13。依据：
   - ADR02/ADR09 全量候选依赖（24 个直接包、104 个锁定版本）在 CPython 3.14.5
     （Windows x64, MSC v.1944）隔离环境安装成功；
   - 功能级冒烟 12/12 通过（FastAPI/Pydantic2/SQLAlchemy2/Psycopg3/Celery/Redis/
     Qdrant/boto3/pdf/docx/xlsx/Pillow/工具链），且锁定清单在第二个全新隔离环境
     完全复现并通过复测（TC-002-INTEGRATION-1 真实通过）。

2. **工程级约束（S01 门禁固化）**：
   - SQLAlchemy 2.1.10 于 Python 3.14 必须使用 PEP 649 原生延迟注解；
     全部 ORM 模块禁止 `from __future__ import annotations`（PEP 563 字符串注解
     会使声明式 `Mapped[int]` 解析抛 MappedAnnotationError，已实测复现）。
   - psycopg 3.3.x 连接串解析使用 `conninfo_to_dict`（`parse_conninfo` 已移除）。

3. **依赖锁定方式**：S01 建立 pyproject.toml 后以 uv.lock 重新生成完整权威锁；
   当前根目录 uv.lock 为历史会话部分产物（55 包），将由权威锁替换；
   S00 过渡期锁定基线为 evidence/s00_requirements_lock.txt（104 固定版本）。

4. **许可结论**：全部候选为宽松许可（MIT/BSD/Apache-2.0/MPL-2.0/MIT-CMU）；
   psycopg 3.3.10 为 LGPL-3.0-only，以未修改库形式使用并记录；
   pdfplumber/pip-audit 的 metadata License 字段缺失，以 dist-info Classifier 实证。

5. **观察项**：starlette TestClient 对 httpx 后端的弃用告警（建议 httpx2），
   S01 起跟踪上游演进，不阻塞当前选型。

## 未决与阻塞
- 真实容器联调（PG/Redis/Qdrant 服务端）：Docker 未安装，对应容器真实轨 BLOCKED，
  待环境具备后按执行图执行，不影响本 ADR 的版本决策。
- 真实外部模型 API：IN02 未授权，MODEL 轨 BLOCKED，与本 ADR 无关。
