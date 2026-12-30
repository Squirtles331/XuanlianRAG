"""S4 当前本地适配器执行可复用仓储契约。

约束：只在 pytest fixture 注入内存仓储，不装配到产品运行入口。
边界：真实 PG/M01/M04/M15 未连接，不用 skip 或 mock PASS 占据真实轨。
"""

import pytest

from tests.wp037.repository_contract import (
    assert_commit_and_rollback,
    assert_detached_state_cannot_write,
    assert_no_dirty_read,
)
from tests.wp037.support import MemoryTransactions


@pytest.mark.contract
def test_s4_repository_atomic_commit_and_rollback() -> None:
    """S4：元数据、命令回执和审计原子事务。

    约束：复用适配器无关断言。
    边界：只证明当前内存测试适配器。
    """
    assert_commit_and_rollback(MemoryTransactions())


@pytest.mark.contract
def test_s4_repository_no_detached_write() -> None:
    """S4：已退出事务对象不可隐式写回。

    约束：避免测试适配器共享可变对象产生虚假成功。
    边界：没有修改生产仓储或数据库。
    """
    assert_detached_state_cannot_write(MemoryTransactions())


@pytest.mark.contract
@pytest.mark.parametrize("rollback", [False, True])
def test_s4_repository_no_dirty_read(rollback: bool) -> None:
    """S4：提交和回滚两种时序都不暴露脏数据。

    约束：等待上限明确，测试真实使用独立线程。
    边界：多连接真实 PG 验证保留未验证。
    """
    assert_no_dirty_read(MemoryTransactions(), rollback=rollback)
