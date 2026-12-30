"""WP-023 人工决定的身份、授权、撤销和防重放检查。

集成用例使用合成签名、真实项目授权与主库事务。
"""

from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.platform.releases.governed import GovernedReleases
from industrial_ai.platform.security.contracts import Action
from industrial_ai.runtime.agent_registry.service import AgentRegistry
from industrial_ai.runtime.task_engine.contracts import RunStatus
from industrial_ai.runtime.task_engine.effects import mark_unknown, record_intent
from industrial_ai.runtime.task_engine.human import HumanActions, HumanRequest
from industrial_ai.runtime.task_engine.leases import Effect
from industrial_ai.runtime.task_engine.service import TaskService
from industrial_ai.runtime.task_engine.worker import WorkerRuntime
from tests.integration.test_wp019_registry import _RegistryFixture
from tests.integration.test_wp020_tasks import _query
from tests.integration.test_wp020_tasks import setup_task as setup_task
from tests.integration.test_wp023_human_decisions import _row, _waiting

pytestmark = pytest.mark.security


@pytest.mark.integration
@pytest.mark.parametrize("scope", ["other_tenant", "other_project", "same_project"])
def test_separate_actor_subject_scope(setup_task, scope):
    """给第二个真实验签主体同样的资源动作，验证租户、项目、审批人绑定。

    跨域时即使提前知道真实待办标识和凭证也无法使用或确认其存在。
    """
    fx, _svc, _ = setup_task
    _, ref, _, data = _waiting(setup_task)
    other = _RegistryFixture(fx.engine)
    if scope != "other_tenant":
        other.tenant = fx.tenant
    if scope != "other_project":
        other.project = fx.project
    other.grant(other.project)
    for row in _query(fx, "SELECT DISTINCT resource_id FROM resource_acl WHERE tenant_id=:t"):
        other.grant(row["resource_id"])
    access = other.authenticate(fx.engine, other.jti, uuid4())
    registry = AgentRegistry(
        fx.engine,
        access,
        frozenset({"registered_qa"}),
        releases=GovernedReleases(fx.engine, access),
    )
    actions = HumanActions(TaskService(fx.engine, access, registry=registry))
    if scope == "same_project":
        assert actions.list_pending()["items"][0]["action_id"] == str(ref)
        assert actions.decide(ref, data, "decision")["state"] == "decided"
        assert _row(fx)["actor"] == other.actor != fx.actor
    else:
        assert actions.list_pending()["items"] == []
        for selected in (ref, uuid4()):
            with pytest.raises(DomainError) as error:
                actions.decide(selected, data, "decision")
            assert error.value.code == ErrorCode.ACL_DENIED
        assert _row(fx)["state"] == "pending"


@pytest.mark.integration
@pytest.mark.parametrize("case", ["role", "read_only", "object_version", "input", "manifest"])
def test_effective_acl_is_not_cached(setup_task, case):
    """检查角色、审批动作、精确对象版本、输入与发布的实时准入。

    管理员角色不能替代指定角色，读权限也不能代替审批权限。
    """
    fx, svc, req = setup_task
    _, ref, item, data = _waiting(setup_task, role="reviewer" if case == "role" else "admin")
    actions = HumanActions(svc)
    if case != "role":
        assert len(actions.list_pending()["items"]) == 1
    if case == "read_only":
        fx.remove(item.subject_ref)
        fx.grant(item.subject_ref, (Action.READ,))
    elif case == "object_version":
        with fx.engine.begin() as conn:
            conn.execute(
                text(
                    "UPDATE resource_acl SET required_object_version='8' "
                    "WHERE tenant_id=:t AND resource_id=:id"
                ),
                {"t": fx.tenant, "id": item.subject_ref},
            )
    elif case == "input":
        fx.remove(req.input_ref)
    elif case == "manifest":
        fx.m04.revoke(req.release_id)
    assert actions.list_pending()["items"] == []
    with pytest.raises(DomainError) as error:
        actions.decide(ref, data, "decision")
    assert error.value.code in {
        ErrorCode.ACL_DENIED,
        ErrorCode.REVOKED,
        ErrorCode.APPROVAL_REQUIRED,
    }
    assert _row(fx)["state"] == "pending"
    assert any(
        not a["allowed"] and a["reason"] == error.value.code
        for a in _query(fx, "SELECT * FROM audit_event WHERE tenant_id=:t AND action='human.check'")
    )


@pytest.mark.integration
def test_wrong_digest_version_nonce_and_revoked_replay(setup_task):
    """凭证、对象版本或摘要错误均不得消耗正确命令的凭证。

    成功后撤销授权，原键原载荷也不能读取旧回执。
    """
    fx, svc, _ = setup_task
    _, ref, item, data = _waiting(setup_task)
    actions = HumanActions(svc)
    for change, code in (
        ({"expected_revision": 8}, ErrorCode.VERSION_CONFLICT),
        ({"subject_digest": "d" * 64}, ErrorCode.VERSION_CONFLICT),
        ({"nonce": "f" * 64}, ErrorCode.ACL_DENIED),
    ):
        with pytest.raises(DomainError) as error:
            actions.decide(ref, data.model_copy(update=change), "retry")
        assert error.value.code == code
        assert _row(fx)["state"] == "pending"
    assert actions.decide(ref, data, "retry")["decision"] == "approve"
    fx.remove(item.subject_ref)
    with pytest.raises(DomainError) as error:
        actions.decide(ref, data, "retry")
    assert error.value.code == ErrorCode.ACL_DENIED
    assert _row(fx)["state"] == "decided"


@pytest.mark.integration
@pytest.mark.parametrize(
    "assignment",
    ["allowed_actions=NULL", "trace_id=NULL", "command_hash=NULL", "subject_version=8"],
)
def test_legacy_or_modified_request_is_not_approvable(setup_task, assignment):
    """旧列空缺和审批发起后被改写的对象都不得授权。

    即使调用者知道正确凭证，也不能给失去版本绑定的待办补猜默认动作。
    """
    fx, svc, _ = setup_task
    _, ref, _, data = _waiting(setup_task)
    with fx.engine.begin() as conn:
        # 只修改本例新建的单行，字段和值均来自用例内固定枚举。
        conn.execute(
            text(f"UPDATE human_action_request SET {assignment} WHERE tenant_id=:t AND id=:id"),
            {"id": ref, "t": fx.tenant},
        )
    actions = HumanActions(svc)
    assert not actions.list_pending()["items"]
    with pytest.raises(DomainError) as error:
        actions.decide(ref, data, "obsolete")
    assert error.value.code == ErrorCode.ACL_DENIED
    assert _row(fx)["state"] == "pending"


@pytest.mark.integration
def test_wait_requires_idle_running_checkpoint(setup_task):
    """排队、错误版本、过期、超出任务时限或领取中的运行均不允许发起。

    失败不能抢占现有工作进程或回滚其租约。
    """
    fx, svc, req = setup_task
    run = UUID(svc.create(req, "run")["run_id"])
    actions = HumanActions(svc)
    data = HumanRequest(
        subject_ref=req.input_ref,
        subject_version=1,
        subject_digest=req.input_digest,
        allowed_actions=("approve",),
        required_role="admin",
        expires_at=req.deadline,
    )
    with pytest.raises(DomainError):
        actions.request(run, 2, data)
    svc.transition(run, 2, RunStatus.RUNNING)
    for version, until, code in (
        (2, req.deadline, ErrorCode.VERSION_CONFLICT),
        (3, req.deadline + timedelta(seconds=1), ErrorCode.DEADLINE_EXCEEDED),
        (3, datetime.now(UTC), ErrorCode.HUMAN_EXPIRED),
    ):
        with pytest.raises(DomainError) as error:
            actions.request(run, version, data.model_copy(update={"expires_at": until}))
        assert error.value.code == code
    worker = WorkerRuntime(svc)
    lease = worker.claim(run, "worker", 30)
    assert lease is not None
    with pytest.raises(DomainError) as error:
        actions.request(run, svc.get_run(run)["row_version"], data)
    assert error.value.code == ErrorCode.EFFECT_UNKNOWN
    assert worker.renew(lease, 30).fence == lease.fence
    assert not _query(fx, "SELECT * FROM human_action_request WHERE tenant_id=:t")


@pytest.mark.integration
def test_unresolved_external_action_is_untouched(setup_task):
    """模拟恢复时发现尚未对账的历史记录，人工确认不得吞掉真实外部风险。

    仅在本地事务中插入虚构动作记录，不调用任何外部工具或付费服务。
    """
    fx, svc, _ = setup_task
    run, ref, _, data = _waiting(setup_task)
    step = UUID(svc.list_steps(run, None, 1)["items"][0]["step_id"])
    with fx.engine.begin() as conn:
        effect = Effect(slot="fixture", args_digest="a" * 64, intent_ref=uuid4())
        record_intent(conn, fx.tenant, run, step, effect)
        mark_unknown(conn, fx.tenant, step)
    for choice in ("approve", "reject"):
        with pytest.raises(DomainError) as error:
            HumanActions(svc).decide(ref, data.model_copy(update={"decision": choice}), choice)
        assert error.value.code == ErrorCode.EFFECT_UNKNOWN
    assert _row(fx)["state"] == "pending"
    assert svc.get_run(run)["status"] == "waiting_human"
    (receipt,) = _query(fx, "SELECT effect_status FROM execution_receipt WHERE tenant_id=:t")
    assert receipt["effect_status"] == "unknown"
