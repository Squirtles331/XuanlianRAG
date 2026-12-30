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
    python tools/check_comments.py [路径...]   # 在 python/ 下检查 src tests tools ../tools
退出码: 0 全部通过；1 存在违规（逐条列出 文件:行号+规则）。
"""

from __future__ import annotations

import argparse
import ast
import io
import re
import tokenize
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_TARGETS = ("src", "tests", "tools", "../tools")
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
FROZEN_VALIDATOR = ROOT.parent / "tools" / "validate_starter.py"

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
    rel = path.relative_to(ROOT.parent, walk_up=True).as_posix()
    try:
        source = path.read_text(encoding="utf-8")
        tree = ast.parse(source, filename=rel)
    except SyntaxError as exc:
        VIOLATIONS.append(f"{rel}: 语法错误无法解析（{exc.msg}）")
        return

    # AST 会把转义换行和相邻字符串折叠，补查实际词元，防止单行伪装。
    # 以起始行聚合，避免中文列偏移在 AST 与 tokenize 中计数不同。
    multiline = {
        token.start[0]
        for token in tokenize.generate_tokens(io.StringIO(source).readline)
        if token.type == tokenize.STRING
        and token.start[0] < token.end[0]
        and CJK.search(token.string)
    }

    def documented(
        scope: ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef,
    ) -> bool:
        """核查语义内容和物理行数。

        空文件没有首个语句，先校验内容再取位置。
        """
        return has_meaningful_multiline_cn(ast.get_docstring(scope)) and (
            scope.body[0].lineno in multiline
        )

    if not documented(tree):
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
    def inspect_public(container: ast.Module | ast.ClassDef) -> None:
        """检查模块公开对象与类成员，排除协议声明和抽象方法的实现要求。

        仅声明接口的对象仍须有文档。普通方法只有常量、空语句或省略号时拒绝。
        """
        protocol = isinstance(container, ast.ClassDef) and any(
            ast.unparse(base).split(".")[-1] == "Protocol" for base in container.bases
        )
        for node in container.body:
            if not isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            if isinstance(node, ast.ClassDef):
                inspect_public(node)
            if not is_public(node.name):
                continue
            if not documented(node):
                VIOLATIONS.append(
                    f"{rel}:{node.lineno}: 公开对象 {node.name} 缺少多行中文 Docstring"
                )
            if isinstance(node, ast.ClassDef) or protocol:
                continue
            if any(ast.unparse(d).split(".")[-1] == "abstractmethod" for d in node.decorator_list):
                continue
            if all(
                isinstance(part, ast.Pass)
                or (isinstance(part, ast.Expr) and isinstance(part.value, ast.Constant))
                for part in node.body
            ):
                VIOLATIONS.append(f"{rel}:{node.lineno}: 函数 {node.name} 仅有占位实现")

    inspect_public(tree)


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
        base = (ROOT / target).resolve()
        # 显式指定 fixture 目录为门禁自测路径时不得被默认排除拦截。
        explicit_fixture = "gate_violations" in base.parts
        if not base.exists():
            VIOLATIONS.append(f"{target}: 检查目标不存在")
            continue
        scanned = 0
        for py in [base] if base.is_file() else sorted(base.rglob("*.py")):
            if not explicit_fixture and (
                any(part in EXCLUDED_PARTS for part in py.parts) or py == FROZEN_VALIDATOR
            ):
                continue
            check_file(py)
            scanned += 1
        if not scanned:
            VIOLATIONS.append(f"{target}: 未检查到 Python 文件")
    if VIOLATIONS:
        print(f"FAIL: {len(VIOLATIONS)} 处注释规范违规")
        for v in VIOLATIONS:
            print("  " + v)
        return 1
    print("注释规范检查 PASS（模块/公开对象多行中文 Docstring，无伪注释/占位）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
