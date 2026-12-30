"""门禁自测（WP-011）：正例（真实代码库通过）与反例（违规 fixture 非零退出）。

覆盖：中文注释门禁、分层架构门禁、密钥扫描门禁；每个门禁至少一个
真实违规 fixture，验证异常时返回明确非零退出与可诊断信息。
"""

import subprocess
import sys
from pathlib import Path

import pytest

# 本文件全部用例属 UNIT 轨（离线，禁公网）。
pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "tests" / "fixtures" / "gate_violations"


def _run(script: str, *args: str) -> subprocess.CompletedProcess[str]:
    """以子进程真实运行门禁脚本。

    参数:
        script: tools/ 下脚本名。
        args: 传给脚本的参数。
    返回:
        CompletedProcess: 含退出码与输出。
    """
    return subprocess.run(
        [sys.executable, "-X", "utf8", str(ROOT / "tools" / script), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        cwd=ROOT,
    )


@pytest.mark.parametrize(
    "script", ["check_architecture.py", "check_comments.py", "check_secrets.py"]
)
@pytest.mark.parametrize("missing", [False, True])
def test_empty_scan_fails(script: str, missing: bool, tmp_path: Path) -> None:
    """工程路径错误时必须拒绝空扫描。

    旧目录可能仍有缓存或已被移走，两种情况都不能产生通过记录。
    """
    target = tmp_path / "old_source" if missing else tmp_path
    result = _run(script, str(target))
    assert result.returncode == 1
    assert "FAIL" in result.stdout
    assert "未检查到 Python 文件" in result.stdout or "检查目标不存在" in result.stdout


class TestCommentsGate:
    """中文注释门禁自测：正例与四类违规反例。

    负例口径：缺 Docstring、单行 Docstring、伪注释、空占位实现，
    每类违规都必须被检出并点名（非零退出）。
    """

    def test_real_codebase_passes(self) -> None:
        """POS：真实代码库（src/tests/tools）全部通过。

        返回:
            None: 断言失败时以 pytest 异常暴露差异输出。
        """
        result = _run("check_comments.py")
        assert result.returncode == 0, result.stdout + result.stderr

    def test_violation_fixture_fails(self) -> None:
        """NEG：违规 fixture（缺 Docstring/单行/伪注释/占位）必须非零退出。

        返回:
            None: 每类违规均需在输出中被点名（可诊断，不静默）。
        """
        result = _run("check_comments.py", str(FIXTURES / "comments"))
        assert result.returncode == 1
        out = result.stdout
        assert "缺少多行中文 Docstring" in out
        assert "伪注释" in out
        assert "占位实现" in out
        assert "escaped.py:7: 公开对象 escaped_only 缺少多行中文 Docstring" in out
        assert "函数 escaped_only 仅有占位实现" in out
        assert "函数 not_implemented_yet 仅有占位实现" in out


class TestArchitectureGate:
    """分层架构门禁自测：正例与分层/PEP649 反例。

    负例口径：domain 层禁止的框架导入与 future annotations 禁令。
    """

    def test_real_src_passes(self) -> None:
        """POS：真实 src/industrial_ai 全部通过。

        返回:
            None: 断言失败时输出违规清单。
        """
        result = _run("check_architecture.py")
        assert result.returncode == 0, result.stdout + result.stderr

    def test_bad_layer_import_fails(self) -> None:
        """NEG：domain 层导入 celery/sqlalchemy 必须被拒绝。

        返回:
            None: 断言失败时输出诊断信息。
        """
        result = _run("check_architecture.py", str(FIXTURES / "arch"))
        assert result.returncode == 1
        assert "domain 层禁止导入" in result.stdout

    def test_future_import_fails(self) -> None:
        """NEG：future annotations 在工程范围内必须被拒绝（PEP 649 约束）。

        返回:
            None: 断言失败时输出诊断信息。
        """
        result = _run("check_architecture.py", str(FIXTURES / "arch"))
        assert result.returncode == 1
        assert "__future__" in result.stdout


class TestSecretsGate:
    """密钥扫描门禁自测：真实代码库无硬编码密钥。

    正例口径：secret 仅允许经外部注入引用，赋值型明文必须为零。
    """

    def test_real_codebase_passes(self) -> None:
        """POS：真实代码库无硬编码密钥。

        返回:
            None: 断言失败时输出疑似泄露清单。
        """
        result = _run("check_secrets.py")
        assert result.returncode == 0, result.stdout + result.stderr
