"""核查台账中通过记录所引用的 Git 版本、证据文件及缺陷复测。

与冻结的结构校验共用规则。只读取本地提交历史，不访问远端，不改变验收状态。
"""

import argparse
import hashlib
import json
import re
import subprocess
from functools import cache
from pathlib import Path

from validate_starter import ROOT, load, validate


@cache
def _verify_commit(commit: str) -> None:
    """确认提交真实存在并属于当前历史，拒绝用分支名或任意命令参数冒充版本。

    CI 必须拉取完整历史，浅克隆无法证明早期工程记录的来源。
    """
    if not re.fullmatch(r"[0-9a-f]{7,40}", commit):
        raise ValueError("缺失或非法的提交摘要")
    subprocess.run(["git", "merge-base", "--is-ancestor", commit, "HEAD"], cwd=ROOT, check=True)


@cache
def _verify_file(reference: str, commit: str) -> str:
    """按提交比对非空的归档证据，返回内容摘要。

    实施步骤可同时引用稍后的复验报告。仅当报告在原提交尚未生成时，
    从当前提交核对后补件。已归档的旧报告不可原地覆盖。
    """
    path = (ROOT / reference).resolve()
    if not any(path.is_relative_to(ROOT / scope) for scope in ("evidence", "docs/acceptance")):
        raise ValueError("证据超出归档目录")
    relative = path.relative_to(ROOT).as_posix()
    if not path.is_file() or relative != reference:
        raise ValueError(f"证据文件缺失或路径不规范 {reference}")
    # Git 在不同系统检出文本时可能改变行尾。比较时仅统一行尾，
    # 不修剪正文或以文件名存在代替内容比对。
    data = path.read_bytes().replace(b"\r\n", b"\n")
    if not data.strip():
        raise ValueError(f"空证据 {relative}")
    for revision in dict.fromkeys((commit, "HEAD")):
        result = subprocess.run(
            ["git", "cat-file", "blob", f"{revision}:{relative}"], cwd=ROOT, capture_output=True
        )
        if result.returncode == 0:
            if result.stdout.replace(b"\r\n", b"\n") != data:
                raise ValueError(f"归档内容已变化 {relative}")
            return hashlib.sha256(data).hexdigest()
    raise ValueError(f"证据尚未归档 {relative}")


def _retested_defects() -> set[str]:
    """从缺陷登记表读取已关闭且包含复测记录的条目。

    未关闭、仅声明已修复、复测列留空的缺陷均不能支撑通过记录。
    """
    lines = (ROOT / "execution/DEFECTS.md").read_text(encoding="utf-8").splitlines()
    closed = set()
    for line in lines:
        columns = [field.strip() for field in line.strip("|").split("|")]
        if (
            len(columns) >= 9
            and columns[-1] == "已关闭"
            and columns[-2] not in {"", "-", "待复测", "NOT_RUN"}
        ):
            closed.add(columns[0])
    return closed


def check_ledger(ledger: dict) -> dict[str, str]:
    """验证步骤、用例和门禁的通过条件，返回证据路径到摘要的映射。

    正式审批由原校验器核对引用与前置关系，工具不代替责任人签核。
    """
    graph, reqs, cases = (
        load(f"{name}.json") for name in ("EXECUTION_GRAPH", "REQUIREMENTS", "TEST_CASES")
    )
    errors = validate(graph, reqs, cases, ledger)
    if errors:
        raise ValueError("、".join(errors))
    closed = _retested_defects()
    digests = {}
    for category in ("steps", "cases", "gates"):
        for key, item in ledger[category].items():
            if item["state"] not in {"ENGINEERING_PASS", "VERIFIED", "PASS"}:
                continue
            if set(item.get("defect_refs", ())) - closed:
                raise ValueError(f"{key} 存在未复测缺陷")
            commit = item.get("commit")
            # 阶段聚合门禁可以只引用下属记录，步骤和用例必须有独立版本。
            if category != "gates" or commit:
                _verify_commit(commit or "")
            for reference in item["evidence"]:
                digests[reference] = _verify_file(reference, commit or "HEAD")
    return digests


def main() -> int:
    """校验真实台账或指定的隔离负例，失败时向 CI 返回非零退出码。

    可选输出仅含已验证的证据路径和摘要，禁止输出证据正文。
    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ledger", type=Path, default=ROOT / "execution/LEDGER.json")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    try:
        digests = check_ledger(json.loads(args.ledger.read_text(encoding="utf-8")))
        if args.output:
            args.output.write_text(json.dumps(digests, indent=2, sort_keys=True), encoding="utf-8")
    except (OSError, ValueError, KeyError, TypeError, subprocess.CalledProcessError) as exc:
        print(f"FAIL 台账证据核查 {exc}")
        return 1
    print(f"台账证据核查通过，核对 {len(digests)} 份归档")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
