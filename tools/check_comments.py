"""中文多行 Docstring 门禁（specs/11_ENGINEERING_OPERATIONS.md 强制规范）。

检查对象与规则：
1. 每个模块必须有模块级 Docstring；
2. 公开类/函数/方法（名称不以 `_` 开头，跳过继承的 dunder）必须具有
   多行中文 Docstring：首行概要 + 至少一行说明，且包含中文字符；
3. 禁止伪注释：模块/类/函数体内非文档位置的裸字符串表达式；
4. 禁止空占位实现：函数体仅由 `...`/`pass` 构成（文档示意除外，本门禁
   覆盖 src/tests/tools，不允许占位）；
5. 迁移脚本目录 migrations/ 豁免（生成文件可经审查豁免形式）。

用法:
    python tools/check_comments.py [路径...]   # 默认检查 src tests tools
退出码: 0 全部通过；1 存在违规（逐条列出 文件:行号+规则）。
"""

from __future__ import annotations

import argparse
import ast
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_TARGETS = ("src", "tests", "tools")
# 迁移与缓存目录豁免（生成文件）。
EXCLUDED_PARTS = {
    "migrations",
    "__pycache__",
    "gate_violations",
    ".venv",
    ".venv-s00",
    "node_modules",
}
# 冻结校验工具（manifest 哈希管理）豁免：其注释形态在 S00 已验收，
# 禁止为满足本门禁而改动冻结文件（DECISIONS D-001/D-004）。
FROZEN_FILES = {"validate_starter.py"}

# 中文字符判定（CJK 统一表意文字范围）。
CJK = re.compile(r"[\u4e00-\u9fff]")

VIOLATIONS: list[str] = []


def is_public(name: str) -> bool:
    """判断顶层定义是否为公开对象（下划线开头为内部实现）。

    参数: name: str。 返回: bool。 异常与事务/幂等约束见模块级说明与冻结契约。
    """
    return not name.startswith("_")


def has_meaningful_multiline_cn(doc: str | None) -> bool:
    """校验 Docstring 是否为多行且含中文说明。

    规则：strip 后必须包含换行（多行），且全文含中文字符。
    单行英文占位（如 "TODO"）一律不通过。
    """
    if not doc:
        return False
    text = doc.strip()
    return ("\n" in text) and bool(CJK.search(text))


def check_file(path: Path) -> None:
    """检查单个 Python 文件的注释规范。

    参数:
        path: 目标文件路径。
    """
    rel = path.relative_to(ROOT).as_posix()
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=rel)
    except SyntaxError as exc:
        VIOLATIONS.append(f"{rel}: 语法错误无法解析（{exc.msg}）")
        return

    # 规则1：模块 Docstring。
    module_doc = ast.get_docstring(tree)
    if not has_meaningful_multiline_cn(module_doc):
        VIOLATIONS.append(f"{rel}:1: 模块缺少多行中文 Docstring")

    # 规则3：伪注释（非文档位置的裸字符串表达式）。
    # 文档位置集合：模块/类/函数体的首条字符串语句（由 get_docstring 语义消费）。
    doc_nodes: set[int] = set()
    for scope in (
        tree,
        *[
            n
            for n in ast.walk(tree)
            if isinstance(n, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
        ],
    ):
        body = getattr(scope, "body", [])
        if (
            body
            and isinstance(body[0], ast.Expr)
            and isinstance(body[0].value, ast.Constant)
            and isinstance(body[0].value.value, str)
        ):
            doc_nodes.add(id(body[0]))
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Expr)
            and isinstance(node.value, ast.Constant)
            and isinstance(node.value.value, str)
            and id(node) not in doc_nodes
        ):
            VIOLATIONS.append(f"{rel}:{node.lineno}: 疑似伪注释（裸字符串未作为 Docstring）")

    # 规则2/4：公开对象 Docstring 与空占位。
    # 范围口径：模块级定义与公开类成员（含嵌套类）；函数体内的闭包/局部类
    # 属内部实现，不纳入 Docstring 强制范围（由中文行注释覆盖关键流程）。
    def iter_public_scopes(container, in_function: bool = False):
        """按层级收集公开定义：函数体内不继续下探。

        参数:
            container: AST 节点（模块或类）。
            in_function: 当前是否处于函数体内部。
        返回:
            迭代器: (节点, 是否位于函数体内)。
        """
        for child in getattr(container, "body", []):
            if isinstance(child, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
                yield child, in_function
                if isinstance(child, ast.ClassDef):
                    yield from iter_public_scopes(child, in_function=False)
            elif isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                yield child, True

    for node, nested in iter_public_scopes(tree):
        if nested or not is_public(node.name):
            continue
        doc = ast.get_docstring(node)
        if not has_meaningful_multiline_cn(doc):
            VIOLATIONS.append(f"{rel}:{node.lineno}: 公开对象 {node.name} 缺少多行中文 Docstring")
        body = [
            s
            for s in node.body
            if not isinstance(s, ast.Expr) or not isinstance(s.value, ast.Constant)
        ]
        if isinstance(node, ast.FunctionDef) and len(body) == 1:
            if isinstance(body[0], ast.Pass):
                VIOLATIONS.append(f"{rel}:{node.lineno}: 函数 {node.name} 仅有占位实现（pass）")
            if (
                isinstance(body[0], ast.Expr)
                and isinstance(body[0].value, ast.Constant)
                and body[0].value.value is ...
            ):
                VIOLATIONS.append(f"{rel}:{node.lineno}: 函数 {node.name} 仅有占位实现（...）")


def main(argv: list[str] | None = None) -> int:
    """执行注释规范检查。

    参数:
        argv: 命令行参数（默认检查 src/tests/tools）。
    返回:
        int: 0=全部通过，1=存在违规。
    """
    parser = argparse.ArgumentParser(description="中文多行 Docstring 门禁")
    parser.add_argument("paths", nargs="*", default=list(DEFAULT_TARGETS))
    args = parser.parse_args(argv)
    for target in args.paths:
        base = ROOT / target
        # 显式指定 fixture 目录为门禁自测路径时不得被默认排除拦截。
        explicit_fixture = "gate_violations" in base.parts
        if not base.exists():
            VIOLATIONS.append(f"{target}: 检查目标不存在")
            continue
        for py in sorted(base.rglob("*.py")):
            if not explicit_fixture and (
                any(part in EXCLUDED_PARTS for part in py.parts) or py.name in FROZEN_FILES
            ):
                continue
            check_file(py)
    if VIOLATIONS:
        print(f"FAIL: {len(VIOLATIONS)} 处注释规范违规")
        for v in VIOLATIONS:
            print("  " + v)
        return 1
    print("注释规范检查 PASS（模块/公开对象多行中文 Docstring，无伪注释/占位）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
