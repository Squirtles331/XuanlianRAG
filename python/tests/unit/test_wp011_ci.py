"""WP-011 持续集成负例，覆盖证据、测试结果、依赖来源和审计清单。

仅变更临时数据。真实归档校验由 CI 在完整 Git 历史执行，测试不访问公网或提供商。
"""

import json
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit
ROOT = Path(__file__).resolve().parents[2]
REPOSITORY = ROOT.parent


def _run(script: str, option: str, path: Path, *, ok: bool = False) -> None:
    """通过与 CI 相同的命令行检查进程退出状态和负例诊断。

    隔离工作目录，避免开发机上非项目输入改变结果。
    """
    # 证据校验依赖仓库历史和根级台账，其他门禁与 Python 工程共享依赖锁。
    # 子进程工作目录刻意保留为临时目录，避免依赖调用方的当前路径。
    tools = (REPOSITORY if script == "check_evidence.py" else ROOT) / "tools"
    result = subprocess.run(
        [sys.executable, "-X", "utf8", str(tools / script), option, str(path)],
        cwd=path.parent,
        capture_output=True,
        encoding="utf-8",
    )
    assert result.returncode == (0 if ok else 1), result.stdout + result.stderr
    if not ok:
        assert "FAIL" in result.stdout, result.stderr


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("commit", "HEAD"),
        ("commit", "0" * 40),
        ("state", "NA"),
        ("evidence", []),
        ("evidence", ["evidence/missing-wp011-record.md"]),
        ("evidence", ["evidence/../README.md"]),
        ("defect_refs", ["DEF-NO-RETEST"]),
    ],
)
def test_invalid_evidence_fails(tmp_path: Path, field: str, value: object) -> None:
    """逐一植入假版本、非法状态、缺失或越界证据、未复测缺陷。

    保留原仓库台账与证据不变，验证失败能阻止 CI 继续。
    """
    ledger = json.loads((REPOSITORY / "execution/LEDGER.json").read_text(encoding="utf-8"))
    ledger["steps"]["STEP-001"][field] = value
    path = tmp_path / "ledger.json"
    path.write_text(json.dumps(ledger), encoding="utf-8")
    _run("check_evidence.py", "--ledger", path)


@pytest.mark.parametrize(
    ("content", "ok"),
    [
        ('<testsuite tests="1"><testcase/></testsuite>', True),
        ('<testsuite tests="0"/>', False),
        ('<testsuite tests="2"><testcase/></testsuite>', False),
        ('<testsuite tests="1"><testcase><skipped/></testcase></testsuite>', False),
        ('<testsuite tests="1"><testcase><error/></testcase></testsuite>', False),
        ('<testsuite tests="1" failures="1"><testcase/></testsuite>', False),
    ],
)
def test_junit_required_cases(tmp_path: Path, content: str, ok: bool) -> None:
    """模拟本地服务不可用导致跳过或没有测试执行的报告。

    即使 pytest 的命令退出码成功，跳过或报告不完整也不能认作通过。
    """
    path = tmp_path / "report.xml"
    path.write_text(content, encoding="utf-8")
    _run("check_ci_reports.py", "--junit", path, ok=ok)


@pytest.mark.parametrize("branch", [False, True])
def test_incomplete_coverage_fails(tmp_path: Path, branch: bool) -> None:
    """只提交总行覆盖率或只有分支标记的空报告不得通过。

    该断言针对收集完整性，不将候选覆盖率数值作为企业已批准阈值。
    """
    path = tmp_path / "coverage.json"
    path.write_text(json.dumps({"meta": {"branch_coverage": branch}, "files": {}}), "utf-8")
    _run("check_ci_reports.py", "--coverage", path)


def test_lock_sbom_and_license_rejections(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """依次验证锁中的无摘要文件、私有索引、清单遗漏和未知许可。

    读取现有公开版本作基线，隔离修改内存中的锁和临时包元数据。
    """
    monkeypatch.syspath_prepend(str(ROOT / "tools"))
    import check_supply_chain as gate

    lock = tomllib.loads((ROOT / "uv.lock").read_text("utf-8"))
    pins = gate._locked_packages(lock)
    with pytest.raises(ValueError, match="报告与锁定"):
        gate._check_inventory([], pins)
    package = next(row for row in lock["package"] if "registry" in row["source"])
    package["wheels"][0].pop("hash")
    with pytest.raises(ValueError, match="摘要"):
        gate._locked_packages(lock)
    package["source"] = {"registry": "https://example.invalid/simple"}
    with pytest.raises(ValueError, match="未知来源"):
        gate._locked_packages(lock)
    metadata = tmp_path / "fixture_wp011-1.0.dist-info"
    metadata.mkdir()
    (metadata / "METADATA").write_text(
        "Metadata-Version: 2.4\nName: fixture-wp011\nVersion: 1.0\nLicense: unknown\n", "utf-8"
    )
    monkeypatch.syspath_prepend(str(tmp_path))
    with pytest.raises(ValueError, match="许可证"):
        gate._license("fixture-wp011", "1.0")


@pytest.mark.parametrize("failure", ["missing", "skipped", "vulnerable", "drift"])
def test_audit_incomplete_or_vulnerable_fails(tmp_path: Path, failure: str) -> None:
    """按锁中公开版本构造离线漏洞审计负例。

    空漏洞数组仅为合成测试输入，不能作为真实 CVE 审计报告归档。
    """
    lock = tomllib.loads((ROOT / "uv.lock").read_text("utf-8"))
    rows = [
        {"name": item["name"], "version": item["version"], "vulns": []}
        for item in lock["package"]
        if "registry" in item["source"]
    ]
    if failure == "missing":
        rows.pop()
    elif failure == "skipped":
        rows[0]["skip_reason"] = "fixture"
    elif failure == "vulnerable":
        rows[0]["vulns"] = [{"id": "fixture"}]
    else:
        rows[0]["version"] = "0.0.0-fixture"
    path = tmp_path / "audit.json"
    path.write_text(json.dumps({"dependencies": rows}), "utf-8")
    _run("check_supply_chain.py", "--audit-report", path)
