"""专用 PG 上的 M04 并发清单读取与重复加锁。

每个事务各自决定扫描偏好，不修改数据库全局参数，不触发真实模型或企业服务。
"""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from sqlalchemy import text

from tests.integration.test_wp020_tasks import setup_task as setup_task

pytestmark = pytest.mark.integration


def test_concurrent_manifest_snapshots_under_different_scan_preferences(setup_task):
    """在同一租户内交错两种查询计划偏好，覆盖同事务重入发布校验。

    屏障只放在首次加锁之前。任何死锁、超时和版本漂移均直接使测试失败。
    """
    fx, _, request = setup_task
    gate = Barrier(2)

    def resolve(index_scan):
        """在当前事务内重复读取同一固定发布。

        配置只影响本测试连接的当前事务，结束后自动恢复。
        """
        with fx.engine.begin() as conn:
            if index_scan:
                conn.execute(text("SET LOCAL enable_seqscan = off"))
            else:
                conn.execute(text("SET LOCAL enable_indexscan = off"))
                conn.execute(text("SET LOCAL enable_bitmapscan = off"))
            gate.wait(timeout=10)
            return [
                fx.m04.resolve_published(request.release_id, conn=conn).manifest_id
                for _ in range(2)
            ]

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(resolve, (True, False)))
    assert results == [[request.release_id, request.release_id]] * 2
