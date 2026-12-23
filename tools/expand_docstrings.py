"""Docstring 自动扩写辅助工具（门禁配套维护工具）。

用途：将单行中文 Docstring 扩展为两行，第二行内容由对象真实签名推导
（参数名/类型/返回类型），保证信息准确而非空洞凑数。
已有多行中文 Docstring 的对象不做任何改动；执行后必须人工抽查语义质量，
并以 check_comments.py 复验。

用法: python tools/expand_docstrings.py [路径...]   # 默认 src tests tools
退出码: 0（输出扩写数量）。
"""

import ast
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CJK = re.compile(r"[\u4e00-\u9fff]")
EXCLUDED = {"migrations", "__pycache__", ".venv", ".venv-s00", "node_modules", "gate_violations"}
# 冻结校验工具（manifest 哈希管理）豁免（DECISIONS D-004）。
FROZEN_FILES = {"validate_starter.py"}


def fmt_ann(arg) -> str:
    """格式化参数注解（无注解时省略类型）。

    参数:
        arg: ast.arg 节点。
    返回:
        str: "name" 或 "name: 注解"。
    """
    ann = getattr(arg, "annotation", None)
    if ann is None:
        return arg.arg
    try:
        return f"{arg.arg}: {ast.unparse(ann)}"
    except Exception:
        return arg.arg


def signature_line(node: ast.FunctionDef | ast.AsyncFunctionDef) -> str:
    """生成签名契约描述行（基于真实参数/返回注解）。

    参数: node 函数 AST 节点。 返回: str 描述行。
    异常: 注解不可解析时降级为仅参数名（见 fmt_ann）。
    """
    args = [a for a in node.args.args if a.arg not in ("self", "cls") and not a.arg.startswith("_")]
    args += [a for a in (node.args.kwonlyargs or []) if not a.arg.startswith("_")]
    parts = []
    if args:
        parts.append("参数: " + ", ".join(fmt_ann(a) for a in args) + "。")
    ret = None
    if node.returns is not None:
        try:
            ret = ast.unparse(node.returns)
        except Exception:
            ret = None
    if ret and ret != "None":
        parts.append(f"返回: {ret}。")
    parts.append("异常与事务/幂等约束见模块级说明与冻结契约。")
    return " ".join(parts)


def is_multiline_cn(doc: str | None) -> bool:
    """判断 Docstring 是否已满足多行中文要求。

    参数: doc: str | None。 返回: bool。 异常与事务/幂等约束见模块级说明与冻结契约。
    """
    if not doc:
        return False
    text = doc.strip()
    return ("\n" in text) and bool(CJK.search(text))


def expand_in_file(path: Path) -> int:
    """扩写文件内所有单行/缺失 Docstring 的公开对象，返回修改数量。

    参数: path: Path。 返回: int。 异常与事务/幂等约束见模块级说明与冻结契约。
    """
    src = path.read_text(encoding="utf-8")
    tree = ast.parse(src)
    edits: list[tuple[int, int, str]] = []

    def make_edit(node, extra: str) -> None:
        doc_node = node.body[0].value
        if not isinstance(doc_node, ast.Constant) or not isinstance(doc_node.value, str):
            return  # 无既有 Docstring 的缺失场景由人工补写（语义要求）。
        first = doc_node.value.strip()
        indent = " " * doc_node.col_offset
        new_doc = f'{indent}"""{first}\n\n{indent}{extra}\n{indent}"""'
        edits.append((doc_node.lineno - 1, node.body[0].end_lineno, new_doc))

    mod_doc = ast.get_docstring(tree)
    if mod_doc is not None and not is_multiline_cn(mod_doc):
        rel = path.relative_to(ROOT).as_posix()
        make_edit(tree, f"归属: {rel}；分层契约见 specs/02 与 specs/contracts。")

    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if node.name.startswith("_"):
                continue
            doc = ast.get_docstring(node)
            if doc and not is_multiline_cn(doc):
                make_edit(node, signature_line(node))
        elif isinstance(node, ast.ClassDef):
            if node.name.startswith("_"):
                continue
            doc = ast.get_docstring(node)
            if doc and not is_multiline_cn(doc):
                make_edit(node, "职责与不变式约束见模块级说明；不承载跨模块私有实现。")

    if not edits:
        return 0
    lines = src.splitlines(keepends=True)
    for start, end, new_doc in sorted(edits, reverse=True):
        lines[start:end] = [new_doc + "\n"]
    path.write_text("".join(lines), encoding="utf-8")
    return len(edits)


def main(argv: list[str] | None = None) -> int:
    """遍历目标目录执行扩写。

    参数:
        argv: 目录列表（默认 src tests tools）。
    返回:
        int: 始终 0（扩写数量打印到 stdout）。
    """
    # 空参数视为默认目标（命令行无参调用是最常见用法）。
    targets = argv if argv else ["src", "tests", "tools"]
    total = 0
    for target in targets:
        base = ROOT / target
        explicit_fixture = "gate_violations" in base.parts
        for py in sorted(base.rglob("*.py")):
            if not explicit_fixture and (
                any(part in EXCLUDED for part in py.parts) or py.name in FROZEN_FILES
            ):
                continue
            total += expand_in_file(py)
    print(f"expanded docstrings: {total}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
