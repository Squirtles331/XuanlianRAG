"""分层架构门禁（specs/02_ARCHITECTURE.md 分层约束 + S00 实测约束）。

检查规则（src/industrial_ai 范围）：
1. domain/ 禁止导入任何框架/基础设施模块（fastapi/sqlalchemy/celery/redis/
   httpx/qdrant_client/boto3/opentelemetry/pydantic 及 industrial_ai 其他层）；
2. contracts/ 禁止导入 ORM/队列（sqlalchemy/celery/redis）与 interfaces；
3. interfaces/ 禁止直接导入 infrastructure（必须经 application 用例编排）；
4. infrastructure/ 禁止导入 interfaces 与 application；
5. 全包禁止 `from __future__ import annotations`（SQLAlchemy 2.1 ×
   Python 3.14 PEP 649 实测约束，见 docs/adr/ADR-S00-001）。

用法: python tools/check_architecture.py
退出码: 0 通过；1 违规（逐条 文件:行）。
"""

from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src" / "industrial_ai"

# 各层禁止导入的第三方模块前缀。
# 层间禁止导入：domain 纯净（仅标准库+公共值对象）；contracts 无 ORM/队列；
# interfaces 不得触基础设施（必须经 application 编排）；infrastructure
# 不得反向依赖接口层与应用层。
_UPLINK = ("industrial_ai.infrastructure", "industrial_ai.interfaces", "industrial_ai.application")
FORBIDDEN_BY_LAYER: dict[str, tuple[str, ...]] = {
    "domain": (
        "fastapi",
        "sqlalchemy",
        "celery",
        "redis",
        "httpx",
        "qdrant_client",
        "boto3",
        "opentelemetry",
        "pydantic",
        "uvicorn",
        "alembic",
        *_UPLINK,
    ),
    "contracts": ("sqlalchemy", "celery", "redis", *_UPLINK),
    "interfaces": ("industrial_ai.infrastructure", "sqlalchemy", "celery", "redis"),
    "infrastructure": ("industrial_ai.interfaces", "industrial_ai.application", "fastapi"),
}
ALL_FUTURE = "__future__"

VIOLATIONS: list[str] = []


def imported_roots(node: ast.Import | ast.ImportFrom) -> list[str]:
    """提取 import 语句的模块根路径列表。

    参数:
        node: import/ImportFrom AST 节点。
    返回:
        list[str]: 被导入模块的根路径（ImportFrom 取 module）。
    """
    if isinstance(node, ast.Import):
        return [alias.name.split(".")[0] for alias in node.names]
    if node.module:
        return [node.module]
    return []


def rel_of(path: Path) -> str:
    """计算相对工程根的路径表示。

    参数:
        path: 任意文件路径。
    返回:
        str: POSIX 风格相对路径（用于违规项输出与证据）。
    """
    return path.relative_to(ROOT).as_posix()


def layer_of(path: Path, base: Path) -> str | None:
    """解析文件所属分层。

    参数:
        path: 目标文件。
        base: 扫描根（真实代码为 src/industrial_ai；fixture 根首段即层名）。
    返回:
        str | None: 层名；包根或非分层文件返回 None。
    """
    parts = path.relative_to(base).parts
    # 真实代码根以 industrial_ai 包目录开始，剥去包名前缀。
    if parts and parts[0] == "industrial_ai":
        parts = parts[1:]
    if len(parts) < 2:
        return None  # 包根 __init__
    top = parts[0]
    return top if top in FORBIDDEN_BY_LAYER else None


def check_file(path: Path, base: Path) -> None:
    """检查单个文件的分层导入约束。

    参数:
        path: 目标文件。
        base: 扫描根（用于解析分层归属）。
    检查项:
        分层禁止导入表、future annotations 禁令；违规逐条记入 VIOLATIONS。
    """
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=rel_of(path))
    layer = layer_of(path, base)
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            if isinstance(node, ast.ImportFrom) and node.module == "__future__":
                VIOLATIONS.append(
                    f"{rel_of(path)}:{node.lineno}: 禁止 from __future__ import "
                    f"annotations（PEP 649 约束）"
                )
                continue
            for root in imported_roots(node):
                if layer and layer in FORBIDDEN_BY_LAYER:
                    for banned in FORBIDDEN_BY_LAYER[layer]:
                        if root == banned or root.startswith(banned + "."):
                            VIOLATIONS.append(
                                f"{rel_of(path)}:{node.lineno}: {layer} 层禁止导入 {root}"
                            )


def main(argv: list[str] | None = None) -> int:
    """执行分层架构检查。

    参数:
        argv: 扫描根路径列表；缺省为 src/industrial_ai。
              支持违规 fixture 根（其首段目录名作为层名），供门禁自测。
    """
    import argparse

    parser = argparse.ArgumentParser(description="分层架构门禁")
    parser.add_argument("roots", nargs="*", default=[str(SRC)])
    args = parser.parse_args(argv)
    for root_arg in args.roots:
        base = (ROOT / root_arg).resolve()
        scanned = 0
        for py in sorted(base.rglob("*.py")):
            if "__pycache__" in py.parts:
                continue
            scanned += 1
            try:
                check_file(py, base)
            except SyntaxError as exc:
                VIOLATIONS.append(f"{rel_of(py)}: 语法错误（{exc.msg}）")
        if not scanned:
            VIOLATIONS.append(f"{root_arg}: 未检查到 Python 文件")
    if VIOLATIONS:
        print(f"FAIL: {len(VIOLATIONS)} 处分层架构违规")
        for v in VIOLATIONS:
            print("  " + v)
        return 1
    print(
        "分层架构检查 PASS（domain 纯净/contracts 无ORM/interfaces 不触infra/"
        "infrastructure 不触interfaces/全包 PEP649）"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
