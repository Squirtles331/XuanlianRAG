"""暂停的固定版本只从列表隐去，不延用停用前的许可。

直接读取仍返回现有冲突码，恢复后仍可见原任务，不复制记录。
"""

from uuid import UUID

import pytest

from industrial_ai.contracts.errors import DomainError, ErrorCode
from tests.integration.test_wp019_registry import _revision
from tests.integration.test_wp020_tasks import setup_task as setup_task

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("dependency", [False, True])
def test_paused_publication_in_task_list(setup_task, dependency):
    """当前发布或模型依赖暂停时仍可查询其他任务。

    两个任务只有第一个依赖 small，避免用空页掩盖整页中断。
    """
    fx, service, task = setup_task
    agent = fx.agent("alternate")
    other = task.model_copy(
        update={"agent_id": agent, "release_id": fx.release(agent, _revision("large", "extractor"))}
    )
    first = UUID(service.create(task, "first")["run_id"])
    second = UUID(service.create(other, "second")["run_id"])
    target = task.release_id
    if dependency:
        target = next(
            dep.manifest_id
            for dep in fx.m04.get(target).pinned_closure
            if dep.resource_key == "small"
        )
    fx.m04.suspend(target)
    with pytest.raises(DomainError) as direct:
        service.get_run(first)
    assert direct.value.code == ErrorCode.VERSION_CONFLICT
    assert service.list_tasks(None, 10)["items"] == [service.get_run(second)]
    fx.m04.resume(target)
    assert len(service.list_tasks(None, 10)["items"]) == 2
