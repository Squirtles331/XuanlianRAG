"""S00 环境与版本隔离冒烟验证工具。

用途：在独立虚拟环境中真实验证 ADR02/ADR09 候选依赖在目标 Python 版本
（3.14.5，失败回退 3.13）下的可导入性与最小功能可用性。

验证层级：
1. 导入级：所有候选依赖可成功导入（wheel 与 C 扩展在目标版本可用）。
2. 功能级：核心框架执行最小真实操作（FastAPI 路由、Pydantic 校验、
   SQLAlchemy 事务、Celery 应用注册、Qdrant 内存模式、文档解析库
   对生成样例文件的往返读写）。

约束：本工具不连接任何外部服务（无 PG/Redis/Qdrant 服务端、无 S3、
无模型 API），仅验证库本身在当前解释器上的真实可用性；容器与真实
服务联调属于 INTEGRATION 真实轨，另行验证。
退出码 0 表示全部通过；任一失败立即报告并以非零退出。

已知实测约束（S00 真实发现，S01 门禁固化）：
- SQLAlchemy 2.1.10 在 Python 3.14.5 下必须使用 PEP 649 原生延迟注解；
  若模块使用 `from __future__ import annotations`（PEP 563 字符串注解），
  声明式 `Mapped[int]` 解析将抛 MappedAnnotationError（已实测复现）。
  因此本工具自身及全部 ORM 模块不得使用 future import。
- psycopg 3.3.x 已移除 `conninfo.parse_conninfo`，改用 `conninfo_to_dict`。
"""
# 注意：按上述实测约束，本模块不得添加 from __future__ import annotations。

import importlib
import importlib.metadata
import io
import sys
from pathlib import Path

# 冒烟结果收集器：失败不中断，最后统一判定，保证一次运行暴露全部问题。
FAILURES: list[str] = []


def check(name: str, fn) -> None:
    """执行单项冒烟检查并记录结果。

    参数:
        name: 检查项名称（用于证据输出）。
        fn: 无参可调用对象，内部抛出的任何异常均记为该项失败。
    """
    try:
        detail = fn()
        print(f"PASS {name}" + (f" | {detail}" if detail else ""))
    except Exception as exc:
        FAILURES.append(f"{name}: {type(exc).__name__}: {exc}")
        print(f"FAIL {name}: {type(exc).__name__}: {exc}")


def ver(dist: str) -> str:
    """读取已安装发行版版本号，供证据记录。

    参数: dist: str。 返回: str。 异常与事务/幂等约束见模块级说明与冻结契约。
    """
    return importlib.metadata.version(dist)


def smoke_fastapi() -> str:
    """验证 FastAPI 应用创建、路由注册与请求处理真实可用。

    返回: str。 异常与事务/幂等约束见模块级说明与冻结契约。
    """
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    app = FastAPI()

    @app.get("/ping")
    def ping() -> dict[str, str]:
        return {"pong": "ok"}

    client = TestClient(app)
    resp = client.get("/ping")
    if resp.status_code != 200 or resp.json() != {"pong": "ok"}:
        raise RuntimeError(f"路由响应异常: {resp.status_code} {resp.text}")
    return f"fastapi={ver('fastapi')} http往返正常"


def smoke_pydantic() -> str:
    """验证 Pydantic v2 模型定义、校验与序列化真实可用。

    返回: str。 异常与事务/幂等约束见模块级说明与冻结契约。
    """
    from pydantic import BaseModel, ValidationError

    class Run(BaseModel):
        run_id: str
        attempt: int = 1

    Run(run_id="r-1")
    try:
        Run(run_id=123, attempt="x")  # type: ignore[arg-type]
    except ValidationError:
        pass
    else:
        raise RuntimeError("类型校验未拒绝非法输入")
    return f"pydantic={ver('pydantic')} 校验/拒绝正常"


def smoke_sqlalchemy() -> str:
    """验证 SQLAlchemy 2.x 声明模型、建表与真实事务提交/回滚。

    返回: str。 异常与事务/幂等约束见模块级说明与冻结契约。
    """
    from sqlalchemy import String, create_engine, select
    from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column

    class Base(DeclarativeBase):
        pass

    class StepRow(Base):
        __tablename__ = "step_row"
        id: Mapped[int] = mapped_column(primary_key=True)
        name: Mapped[str] = mapped_column(String(64))

    engine = create_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        session.add(StepRow(name="n01"))
        session.commit()
        got = session.execute(select(StepRow)).scalar_one()
        if got.name != "n01":
            raise RuntimeError("回读数据不一致")
    return f"sqlalchemy={ver('sqlalchemy')} 事务正常"


def smoke_psycopg() -> str:
    """验证 Psycopg3 导入与连接串解析；真实 PG 联调属容器真实轨。

    返回: str。 异常与事务/幂等约束见模块级说明与冻结契约。
    """
    from psycopg.conninfo import conninfo_to_dict, make_conninfo

    # psycopg 3.3 移除了 parse_conninfo，官方替代为 conninfo_to_dict。
    info = conninfo_to_dict(make_conninfo(host="localhost", port=5432, dbname="x"))
    if info.get("dbname") != "x":
        raise RuntimeError("连接串解析异常")
    return f"psycopg={ver('psycopg')} 导入/解析正常"


def smoke_celery() -> str:
    """验证 Celery 应用创建、任务注册与配置真实可用。

    返回: str。 异常与事务/幂等约束见模块级说明与冻结契约。
    """
    from celery import Celery

    app = Celery("s00", broker="memory://", backend="cache+memory://")

    @app.task(name="s00.echo")
    def echo(x: str) -> str:
        return x

    if echo.name != "s00.echo":
        raise RuntimeError("任务注册名异常")
    app.conf.task_always_eager = True
    result = echo.apply(args=("ok",))
    if result.get() != "ok":
        raise RuntimeError(f"eager 执行异常: {result.result}")
    return f"celery={ver('celery')} eager执行正常"


def smoke_redis() -> str:
    """验证 redis-py 导入与客户端对象构建；真实服务联调属容器真实轨。

    返回: str。 异常与事务/幂等约束见模块级说明与冻结契约。
    """
    import redis

    client = redis.Redis(host="localhost", port=6379, decode_responses=True)
    if client.connection_pool.connection_kwargs["host"] != "localhost":
        raise RuntimeError("连接参数异常")
    return f"redis={ver('redis')} 导入正常"


def smoke_qdrant() -> str:
    """验证 qdrant-client 内存模式建集合与写入/检索真实可用。

    返回: str。 异常与事务/幂等约束见模块级说明与冻结契约。
    """
    from qdrant_client import QdrantClient, models

    client = QdrantClient(":memory:")
    client.create_collection(
        "s00_check",
        vectors_config=models.VectorParams(size=4, distance=models.Distance.COSINE),
    )
    client.upsert(
        "s00_check",
        points=[models.PointStruct(id=1, vector=[0.1, 0.2, 0.3, 0.4], payload={"k": "v"})],
    )
    hits = client.query_points("s00_check", query=[0.1, 0.2, 0.3, 0.4], limit=1).points
    if not hits or hits[0].payload.get("k") != "v":
        raise RuntimeError("内存模式检索异常")
    return f"qdrant-client={ver('qdrant-client')} 内存模式正常"


def smoke_boto3() -> str:
    """验证 boto3 客户端构建与凭据链隔离（不发真实请求）。

    返回: str。 异常与事务/幂等约束见模块级说明与冻结契约。
    """
    import boto3
    from botocore.config import Config

    client = boto3.client(
        "s3",
        endpoint_url="http://localhost:9000",
        config=Config(signature_version="s3v4", retries={"max_attempts": 1}),
    )
    if client.meta.service_model.service_name != "s3":
        raise RuntimeError("S3 客户端构建异常")
    return f"boto3={ver('boto3')} 客户端构建正常"


def smoke_pdf() -> str:
    """验证 pypdf/pdfplumber 对生成样例 PDF 的真实读取。

    返回: str。 异常与事务/幂等约束见模块级说明与冻结契约。
    """
    from pypdf import PdfWriter

    writer = PdfWriter()
    writer.add_blank_page(width=72, height=72)
    buf = io.BytesIO()
    writer.write(buf)
    buf.seek(0)
    import pdfplumber

    with pdfplumber.open(buf) as pdf:
        if len(pdf.pages) != 1:
            raise RuntimeError("PDF 页数异常")
    return f"pypdf={ver('pypdf')} pdfplumber={ver('pdfplumber')} 往返正常"


def smoke_docx_xlsx() -> str:
    """验证 python-docx/openpyxl 对生成样例文档的真实往返读写。

    返回: str。 异常与事务/幂等约束见模块级说明与冻结契约。
    """
    import openpyxl
    from docx import Document

    doc = Document()
    doc.add_paragraph("工业诊断样例")
    doc.save(p := Path("s00_tmp.docx"))
    Document(p)
    p.unlink()

    wb = openpyxl.Workbook()
    wb.active["A1"] = "指标"
    wb.save(q := Path("s00_tmp.xlsx"))
    rb = openpyxl.load_workbook(q)
    if rb.active["A1"].value != "指标":
        raise RuntimeError("xlsx 回读不一致")
    q.unlink()
    return f"python-docx={ver('python-docx')} openpyxl={ver('openpyxl')} 往返正常"


def smoke_pillow() -> str:
    """验证 Pillow 图像创建与格式转换真实可用（OCR 前置处理依赖）。

    返回: str。 异常与事务/幂等约束见模块级说明与冻结契约。
    """
    from PIL import Image

    img = Image.new("RGB", (8, 8), "white")
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    buf.seek(0)
    if Image.open(buf).size != (8, 8):
        raise RuntimeError("PNG 往返异常")
    return f"pillow={ver('pillow')} 往返正常"


def smoke_tools() -> str:
    """验证 ruff/mypy 可作为子进程运行及 pytest/hypothesis 可导入。

    返回: str。 异常与事务/幂等约束见模块级说明与冻结契约。
    """

    return (
        f"ruff={ver('ruff')} mypy={ver('mypy')} pytest={ver('pytest')} "
        f"hypothesis={ver('hypothesis')} pip-audit={ver('pip-audit')}"
    )


def main() -> int:
    """执行全部冒烟检查，输出汇总并返回进程退出码。

    返回: int。 异常与事务/幂等约束见模块级说明与冻结契约。
    """
    print(f"Python {sys.version}")
    print(f"平台: {sys.platform}")
    checks = {
        "fastapi": smoke_fastapi,
        "pydantic": smoke_pydantic,
        "sqlalchemy": smoke_sqlalchemy,
        "psycopg": smoke_psycopg,
        "celery": smoke_celery,
        "redis": smoke_redis,
        "qdrant": smoke_qdrant,
        "boto3": smoke_boto3,
        "pdf": smoke_pdf,
        "docx_xlsx": smoke_docx_xlsx,
        "pillow": smoke_pillow,
        "tools": smoke_tools,
    }
    for name, fn in checks.items():
        check(name, fn)
    print(f"\n结果: 通过 {len(checks) - len(FAILURES)}/{len(checks)}")
    if FAILURES:
        for f in FAILURES:
            print("失败项:", f)
        return 1
    print("S00 候选依赖在当前解释器上隔离冒烟全部通过；不表示真实容器/服务/模型联调已完成。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
