"""验证 pytest 的 JUnit 报告和合并后的 coverage.py 分支数据。

拒绝未执行、跳过、缺失源码或格式错误的结果。覆盖率数值按未批准的建议值展示。
"""

import argparse
import json
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "src/industrial_ai"
CORE = {
    "授权": "platform/security/",
    "状态机": "infrastructure/persistence/uow.py",
    "预算": "platform/resources/",
    "对账": "platform/resources/ledger.py",
    "联合发布": "platform/releases/",
}


def check_junit(path: Path) -> None:
    """确认实际执行测试，并拒绝包括依赖缺失在内的所有跳过。

    逐项检查子节点与汇总数量，不能用空报告或仅有汇总数字的文件通过门禁。
    """
    root = ET.parse(path).getroot()
    cases = list(root.iter("testcase"))
    count = sum(int(suite.attrib["tests"]) for suite in root.iter("testsuite"))
    if not cases or count != len(cases):
        raise ValueError("JUnit 用例为空或计数不一致")
    for status, counter in (("skipped", "skipped"), ("failure", "failures"), ("error", "errors")):
        if root.find(f".//{status}") is not None or any(
            int(suite.get(counter, "0")) for suite in root.iter("testsuite")
        ):
            raise ValueError(f"JUnit 存在 {status}，请检查测试报告")
    print(f"JUnit 实际通过 {count} 项，无跳过")


def _show(label: str, rows: list[dict], kind: str, target: int) -> None:
    """依据命中数与真实分母计算百分比，避免把行与分支混为一个指标。

    缺少统计或覆盖数据无效时失败。候选数值只用于发现差距，不自行批准阈值。
    """
    covered, total, missing = 0, 0, 0
    for row in rows:
        hit = row[f"covered_{kind}"]
        size = row["num_statements" if kind == "lines" else "num_branches"]
        miss = row[f"missing_{kind}"]
        if any(type(n) is not int or n < 0 for n in (hit, size, miss)) or hit + miss != size:
            raise ValueError(f"{label} 覆盖率统计不一致")
        covered += hit
        total += size
        missing += miss
    if not total:
        raise ValueError(f"{label} 未收集到覆盖率分母")
    rate = 100 * covered / total
    gap = max(0, target - rate)
    print(
        f"{label} {covered}/{total} ({rate:.2f}%)，未命中 {missing}，"
        f"建议 ≥{target}%，差 {gap:.2f} 个百分点"
    )


def check_coverage(path: Path) -> None:
    """核对报告是否包含当前项目所有 Python 源文件，分组展示核心分支。

    只使用完整源码分母，避免通过忽略未执行模块提升覆盖率。
    """
    report = json.loads(path.read_text(encoding="utf-8"))
    if report["meta"]["branch_coverage"] is not True:
        raise ValueError("未启用分支覆盖率")
    files = {name.replace("\\", "/"): result["summary"] for name, result in report["files"].items()}
    expected = {item.relative_to(ROOT).as_posix() for item in SOURCE.rglob("*.py")}
    if files.keys() != expected or len(files) != len(report["files"]):
        raise ValueError("覆盖率报告源文件清单与实际项目不一致")
    # 合并两台机器的覆盖记录时应按代码位置去重，不能直接相加两份百分比。
    # 总行数和分支数须与逐文件的汇总一致，按组计算时同样核验每一项的分母。
    for field in ("num_statements", "num_branches", "covered_lines", "covered_branches"):
        if sum(row[field] for row in files.values()) != report["totals"][field]:
            raise ValueError(f"覆盖率明细和汇总不一致 {field}")
    print("以下覆盖率建议值尚未获企业批准，仅报告差距")
    _show("整体行", list(files.values()), "lines", 85)
    _show("整体分支", list(files.values()), "branches", 75)
    for label, scope in CORE.items():
        rows = [row for name, row in files.items() if name.startswith("src/industrial_ai/" + scope)]
        _show(label + "分支", rows, "branches", 90)
    artifact = [
        row for name, row in files.items() if name.startswith("src/industrial_ai/engines/artifact/")
    ]
    if artifact:
        _show("正式成果发布分支", artifact, "branches", 90)
    else:
        print("正式成果发布 M25 尚无独立覆盖率，不能以联合发布 M04 的数据替代")


def main() -> int:
    """校验指定测试制品，解析失败或必要信息缺失返回非零。

    不打印可能包含请求、凭据或异常上下文的 JUnit 正文。
    """
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--junit", type=Path)
    group.add_argument("--coverage", type=Path)
    args = parser.parse_args()
    try:
        if args.junit:
            check_junit(args.junit)
        else:
            check_coverage(args.coverage)
    except (OSError, KeyError, ValueError, TypeError, ET.ParseError) as exc:
        print(f"FAIL 测试报告核查 {exc}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
