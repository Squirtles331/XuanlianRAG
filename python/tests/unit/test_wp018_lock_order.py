"""M04 租户快照的确定性取锁顺序回归。

对实际装载函数提交的 SQL 作断言，避免仅凭并发用例偶然未出现死锁作判断。
"""

from unittest.mock import Mock
from uuid import uuid4

import pytest
from sqlalchemy import Connection

from industrial_ai.platform.releases.pg_store import _load_state
from industrial_ai.platform.releases.service import ReleaseService

pytestmark = pytest.mark.unit


def test_snapshot_locks_all_rows_in_one_stable_order() -> None:
    """所有写锁扫描必须在数据库取锁前按不可变主键排序。

    同一事务的后续装载可能已持有前一批锁，必须保持跨表顺序和租户过滤。
    """
    tenant = uuid4()
    conn = Mock(spec=Connection)
    conn.execute.return_value.mappings.return_value = ()
    _load_state(conn, ReleaseService(), tenant)
    statements = [
        (" ".join(str(item.args[0]).split()), item.args[1])
        for item in conn.execute.call_args_list
        if "FOR UPDATE" in str(item.args[0])
    ]
    tables = (
        "release_manifest",
        "config_revision",
        "config_binding",
        "active_binding",
        "agent_binding",
        "release_rollout",
        "run_release_pin",
    )
    assert statements == [
        (f"SELECT * FROM {table} WHERE tenant_id = :t ORDER BY id FOR UPDATE", {"t": tenant})
        for table in tables
    ]
