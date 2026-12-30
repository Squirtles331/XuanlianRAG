"""独立连接并发调用相同委派的 PostgreSQL 验证。

检查计划锁前后的重放与费用预留调用次数。
"""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import uuid4

import pytest
from sqlalchemy import text

from industrial_ai.contracts.errors import DomainError, ErrorCode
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


@pytest.mark.parametrize("kind", ["revoked", "root", "budget"])
def test_invalid_assignment_rolls_back_before_publication(collab, kind):
    """使用真实项目事务验证委派创建期间撤权和父级引用错配。

    受信端口发生异常时，已登记的子命令和事务内其他写入均须回滚。
    """
    db, auth, rev, plans, _ = collab
    live = [auth.scope]
    item = rev.plan.items[0]
    with db.begin() as conn:
        conn.execute(text("CREATE TEMP TABLE pending_effects(marker text) ON COMMIT DROP"))

        def reserve(c, *args):
            """在调用方事务登记合成预留标记。

            回滚后不能遗留本次标记。
            """
            c.execute(text("INSERT INTO pending_effects VALUES ('reservation')"))
            return auth.budget_ref if kind == "budget" else uuid4()

        def child(c, *args):
            """模拟创建时权限收窄或返回了错误的父级编号。

            使用同一事务插入临时标记，避免接触真实子任务。
            """
            c.execute(text("INSERT INTO pending_effects VALUES ('child')"))
            if kind == "revoked":
                live[0] = auth.scope.model_copy(update={"objects": frozenset()})
            return auth.root_run if kind == "root" else uuid4()

        service = Delegator(plans, lambda *_: live[0], reserve, child)
        with pytest.raises(DomainError) as exc, conn.begin_nested():
            service.assign(conn, auth, rev, item.item_id)
        assert exc.value.code == ErrorCode.DELEGATION_DENIED
        assert conn.scalar(text("SELECT count(*) FROM pending_effects")) == 0
        assert (
            conn.scalar(
                text("SELECT count(*) FROM assignment WHERE plan_id=:id"), {"id": rev.plan.plan_id}
            )
            == 0
        )
