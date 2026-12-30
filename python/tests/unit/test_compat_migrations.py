"""检查候选迁移是否错误地把独立工程前置串联起来。

两个分支都应能从正式版本开始，最终形成唯一可升级终点。
"""

import pytest
from alembic.config import Config
from alembic.script import ScriptDirectory

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    ("target", "expected"),
    [
        ("0035", {"0022", "0030", "0033", "0034", "0035"}),
        ("0036", {"0021", "0027", "0025", "0026", "0028", "0029", "0036"}),
    ],
)
def test_no_other_gate_required(target, expected):
    """任一路先恢复时，升级不得夹带另一条链的候选表。

    明确固定 0024 基线，防止将来用新迁移掩盖旧分支之间的反向依赖。
    """
    graph = ScriptDirectory.from_config(Config("alembic.ini"))
    assert {r.revision for r in graph.iterate_revisions(target, "0024")} == expected


def test_release_unifies_both_paths():
    """联合成果的建表必须等两条候选链就绪。

    最终只暴露一个升级目标，尚未部署的版本号不用于推测依赖顺序。
    """
    graph = ScriptDirectory.from_config(Config("alembic.ini"))
    assert set(graph.get_revision("0039").down_revision) == {"0035", "0036"}
    assert graph.get_current_head() == "0031"
    assert graph.get_revision("0031").down_revision == "0039"
