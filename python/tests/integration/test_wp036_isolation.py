"""独立连接并发调用相同委派的 PostgreSQL 验证。

检查计划锁前后的重放与费用预留调用次数。
"""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import uuid4

import pytest

from industrial_ai.runtime.collaboration.delegation import Delegator
from tests.integration.test_wp033_collaboration import collab as collab

pytestmark = pytest.mark.integration


def test_concurrent_assignment_dedup(collab):
    """同一命令在两个真实事务中只登记一次。

    并行重试均获得相同的子运行引用。
    """
    db, auth, rev, plans, _ = collab
    barrier = Barrier(2, timeout=10)
    charges = []
    service = Delegator(
        plans,
        lambda *args: auth.scope,
        lambda *args: charges.append(args[-1]) or uuid4(),
        lambda *args: uuid4(),
    )
    item = rev.plan.items[0]

    def run(index):
        """每路使用独立连接，模拟同一命令被并行唤醒。

        连接在测试线程内提交和归还。
        """
        with db.begin() as c:
            barrier.wait()
            return service.assign(c, auth, rev, item.item_id)

    with ThreadPoolExecutor(max_workers=2) as pool:
        first, second = pool.map(run, range(2))
    assert first == second and charges == [first.effect]
