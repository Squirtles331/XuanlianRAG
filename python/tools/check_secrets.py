"""密钥与敏感信息入库门禁（specs/05_MODEL_SECURITY_RELEASE.md 安全约束）。

检查范围：Python 工程的 src、tests、tools、migrations 和仓库公共 tools 中的密钥模式：
- 常见密钥前缀（sk-、AKIA、xoxb、ghp_ 等）；
- 赋值型明文（password/secret/token/api_key = "字面量"，排除空值/
  占位符/环境变量引用/测试样例标记）。

约束：secret 仅允许经外部注入引用（配置项引用名称不算泄露）。
用法: python tools/check_secrets.py [路径...]
退出码: 0 通过；1 发现疑似硬编码密钥。
"""

from __future__ import annotations

import argparse
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_TARGETS = ("src", "tests", "tools", "migrations", "../tools")
EXCLUDED_PARTS = {"__pycache__", "gate_violations", ".venv", ".venv-s00", "node_modules", ".git"}

# 高置信密钥前缀（出现即报告，含在注释中也不允许）。
KEY_PREFIXES = re.compile(
    r"\b(sk-[A-Za-z0-9]{16,}|AKIA[0-9A-Z]{16}|xoxb-[0-9A-Za-z-]{10,}|"
    r"ghp_[A-Za-z0-9]{20,}|AIza[0-9A-Za-z_-]{30,})"
)
# 赋值型明文：排除空值、占位符（<xxx>/xxx/your-/example/changeme/样例）与
# 环境变量引用（os.environ/getenv/INDUSTRIAL_ 前缀引用名）。
ASSIGN_SECRET = re.compile(
    r"(?i)(password|secret|api[_-]?key|access[_-]?token)\s*[=:]\s*"
    r"[\"']([^\"']{6,})[\"']"
)
PLACEHOLDER = re.compile(
    r"(?i)^(<[^>]+>|xxx+|your[-_].*|example.*|changeme|sample|"
    r"test[-_]?value|dummy|placeholder|\$\{.*\})$"
)


def scan_file(path: Path) -> list[str]:
    """扫描单文件中的疑似硬编码密钥。

    参数:
        path: 目标文件。
    返回:
        list[str]: 违规描述（文件:行号+规则）。
    """
    rel = path.relative_to(ROOT.parent, walk_up=True).as_posix()
    findings: list[str] = []
    try:
        text = path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        return findings  # 二进制/非 UTF-8 文件跳过
    for lineno, line in enumerate(text.splitlines(), start=1):
        if KEY_PREFIXES.search(line):
            findings.append(f"{rel}:{lineno}: 疑似真实密钥前缀")
            continue
        m = ASSIGN_SECRET.search(line)
        if m and not PLACEHOLDER.match(m.group(2)):
            # 环境变量引用与纯数值/布尔开关不算密钥明文。
            value = m.group(2)
            if value.startswith(("os.", "env.", "$", "INDUSTRIAL_")):
                continue
            findings.append(f"{rel}:{lineno}: 疑似明文 {m.group(1)} 赋值")
    return findings


def main(argv: list[str] | None = None) -> int:
    """执行密钥扫描。

    返回:
        int: 0=未发现，1=发现疑似泄露。
    """
    parser = argparse.ArgumentParser(description="密钥入库门禁")
    parser.add_argument("paths", nargs="*", default=list(DEFAULT_TARGETS))
    args = parser.parse_args(argv)
    findings: list[str] = []
    for target in args.paths:
        base = (ROOT / target).resolve()
        # 显式指定 fixture 目录为门禁自测路径时不得被默认排除拦截。
        explicit_fixture = "gate_violations" in base.parts
        files = [base] if base.is_file() else sorted(base.rglob("*.py"))
        scanned = 0
        for py in files:
            if not explicit_fixture and any(part in EXCLUDED_PARTS for part in py.parts):
                continue
            findings.extend(scan_file(py))
            scanned += 1
        if not scanned:
            findings.append(f"{target}: 未检查到 Python 文件")
    if findings:
        print(f"FAIL: 密钥扫描发现 {len(findings)} 个问题")
        for f in findings:
            print("  " + f)
        return 1
    print("密钥扫描 PASS（未发现硬编码密钥；secret 均经外部注入引用）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
