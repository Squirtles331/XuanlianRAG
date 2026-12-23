"""S00 候选依赖许可证与版本报告工具。

用途：对 ADR02/ADR09 候选依赖采集已安装版本与许可证信息，输出
机器可读清单，作为 STEP-004 许可核查证据。CVE 扫描由 pip-audit
单独执行并留档。

约束：仅读取本地已安装发行版元数据，不访问外部服务、不安装任何包。
"""

from __future__ import annotations

import importlib.metadata as im
import sys

# STEP-003 试装并冒烟通过的全量候选依赖清单（安装名 = PyPI 发行版名）。
CANDIDATES = [
    "fastapi",
    "uvicorn",
    "pydantic",
    "pydantic-settings",
    "httpx",
    "sqlalchemy",
    "psycopg",
    "alembic",
    "redis",
    "celery",
    "qdrant-client",
    "boto3",
    "pypdf",
    "pdfplumber",
    "python-docx",
    "openpyxl",
    "pillow",
    "pytest",
    "pytest-asyncio",
    "pytest-cov",
    "hypothesis",
    "ruff",
    "mypy",
    "pip-audit",
]


def main() -> int:
    """输出每项候选的版本与许可证，返回是否全部已安装。

    返回: int。 异常与事务/幂等约束见模块级说明与冻结契约。
    """
    missing = []
    print("package|version|license")
    for name in CANDIDATES:
        try:
            meta = im.metadata(name)
        except im.PackageNotFoundError:
            missing.append(name)
            print(f"{name}|NOT_INSTALLED|-")
            continue
        lic = meta.get("License") or meta.get("License-Expression") or "UNKNOWN"
        print(f"{name}|{meta['Version']}|{lic.replace(chr(10), ' / ')}")
    if missing:
        print("缺失:", ",".join(missing), file=sys.stderr)
        return 1
    print("全部候选已安装，许可证信息采集完成。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
