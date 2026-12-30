"""WP-051 专用数据库内的真实意图、首次发起与只读对账。

使用虚构租户、真实 M04/M09 和本地业务合同，不访问外部网络。
"""

from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest
from sqlalchemy import text

from industrial_ai.capabilities.tools.contracts import (
    AddRevision,
    BindRelease,
    CreateTool,
    EffectReceipt,
    Selected,
    fingerprint,
)
from industrial_ai.capabilities.tools.invocation import (
    Adapter,
    BusinessResponse,
    InvocationPorts,
    RuntimeReceipt,
    ToolInvocations,
)
from industrial_ai.capabilities.tools.service import ToolRegistry
from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.runtime.task_engine.effects import commit_effect, mark_unknown, record_intent
from industrial_ai.runtime.task_engine.leases import Effect, Output
from tests.integration.test_wp019_registry import fx as fx
from tests.unit.test_wp050_tools import call, catalog, sample_connector

pytestmark = pytest.mark.integration


def _register(fx, submit, lookup=None):
    """登记虚构业务工具并锁定真实 M09 意图。

    本地回执读取仅面向本用例的合成租户和固定步骤。
    """
    item = sample_connector()
    store = catalog(item)
    registry = ToolRegistry(
        fx.engine,
        fx.access,
        store,
        releases=fx.m04,
        authorize_call=lambda conn, access, c, adapter, m: c == request,
    )
    info = registry.create(CreateTool(tool_key=item.tool_key), "create")
    fx.grant(info.tool_id)
    fx.grant(item.spec.connector_id)
    revision = registry.revise(
        info.tool_id, AddRevision(expected_revision=1, spec=item.spec), "add"
    )
    template = registry.validate(info.tool_id, Selected(version=1))
    manifest = fx.manifest(template.model_dump(mode="json"))
    registry.bind(
        info.tool_id,
        BindRelease(expected_revision=revision.row_version, version=1, manifest_id=manifest),
        "publish",
    )
    agent = fx.manifest(
        {
            "resource_kind": "agent",
            "resource_key": "fixture",
            "version": "1",
            "config": {"label": "fixture"},
            "dependencies": [
                {"resource_kind": "tool", "resource_key": item.tool_key, "required_version": "1"}
            ],
        }
    )
    step, root = uuid4(), uuid4()
    scope = dict(tenant=fx.tenant, root=root, step=step, task=uuid4(), owner=fx.actor)
    request = call(
        tenant_id=fx.tenant,
        project_id=fx.project,
        principal_id=fx.actor,
        trace_id=fx.access.trace_id,
        release_id=agent,
        run_id=root,
        root_run_id=root,
    )
    with fx.engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO task(id,tenant_id,idempotency_key,payload_hash,owner,"
                "request_type,status) VALUES (:task,:tenant,'fixture',:hash,:owner,"
                "'agent','open')"
            ),
            {**scope, "hash": "a" * 64},
        )
        conn.execute(
            text(
                "INSERT INTO task_run(id,tenant_id,task_id,root_run_id,run_kind,status) "
                "VALUES (:root,:tenant,:task,:root,'agent','running')"
            ),
            scope,
        )
        conn.execute(
            text(
                "INSERT INTO step_run(id,tenant_id,run_id,logical_node_id,occurrence,"
                "step_status,effect_policy) VALUES (:step,:tenant,:root,'fixture',1,"
                "'running','receipt')"
            ),
            scope,
        )
        key = record_intent(
            conn,
            fx.tenant,
            root,
            step,
            Effect(
                slot="tool.inventory",
                args_digest=fingerprint(request.arguments),
                intent_ref=uuid4(),
            ),
        )
    request = request.model_copy(update={"effect_key": key})

    def read(conn, invocation, review):
        """在当前数据库事务内读取专用回执。

        不以发起关联表推测 M09 的结果。
        """
        assert invocation == request
        row = (
            conn.execute(
                text(
                    "SELECT * FROM execution_receipt WHERE tenant_id=:tenant "
                    "AND step_id=:step FOR SHARE"
                ),
                scope,
            )
            .mappings()
            .one()
        )
        return RuntimeReceipt(
            receipt=EffectReceipt(receipt_id=row["id"], run_id=root, effect_key=row["effect_key"]),
            tenant_id=fx.tenant,
            project_id=fx.project,
            root_run_id=root,
            slot=row["effect_slot"],
            args_digest=row["canonical_args_hash"],
            status=row["effect_status"],
            response_ref=row["response_ref"],
        )

    return (
        ToolInvocations(
            fx.engine,
            fx.access,
            store,
            InvocationPorts(registry.admit, read, lambda c, req, res: req == request),
            [Adapter("ERP", item, submit, lookup)],
        ),
        request,
        step,
    )


def test_duplicate_request_commits_once(fx) -> None:
    """TC-051-INTEGRATION-1 并发重复请求只允许一个本地适配器实际执行。

    工作进程提交前后查证相同动作，任何重放都不能再次发起。
    """
    source = uuid4()
    fx.grant(source)
    calls = []

    def submit(request):
        """在测试内实现只读 ERP 请求和来源绑定。

        不包含真实访问地址。
        """
        calls.append(request)
        return BusinessResponse(
            effect_key=request.effect_key,
            arguments_digest=request.arguments_digest,
            source_ref=source,
            source_version="1",
            classification="D2_internal",
            payload=request.arguments,
        )

    service, request, step = _register(fx, submit)

    def invoke(_):
        """并发竞争同一个动作。

        未抢到的调用应进入待对账状态。
        """
        try:
            return service.invoke(request).source_ref
        except DomainError as exc:
            return exc.code

    with ThreadPoolExecutor(2) as pool:
        assert set(pool.map(invoke, range(2))) == {source, ErrorCode.EFFECT_UNKNOWN}
    assert len(calls) == 1
    assert service.reconcile(request).observation == "unconfirmed"
    output = Output(ref=uuid4(), digest="b" * 64)
    with fx.engine.begin() as conn:
        commit_effect(conn, fx.tenant, step, request.effect_key, output)
    assert service.reconcile(request).response_ref == output.ref
    with pytest.raises(DomainError):
        service.invoke(request)
    assert len(calls) == 1


def test_timeout_queries_only_and_revocation(fx) -> None:
    """调用超时只允许查询既有请求，不能代为确认 M09 状态。

    操作后撤销来源权限将阻断后续查证。
    """
    source = uuid4()
    fx.grant(source)
    calls = []

    def submit(req):
        """模拟无法确定实际处理结果的超时。

        供应方消息不能进入拒绝回执。
        """
        calls.append(req)
        raise TimeoutError("confidential")

    def lookup(key, timeout):
        """以原始动作记录生成虚构供应方回查证据。

        回查方法与原始请求方法分开。
        """
        return BusinessResponse(
            effect_key=key,
            arguments_digest=calls[0].arguments_digest,
            source_ref=source,
            source_version="1",
            classification="D2_internal",
            payload=calls[0].arguments,
        )

    service, request, step = _register(fx, submit, lookup)
    with pytest.raises(DomainError) as exc:
        service.invoke(request)
    assert exc.value.code == ErrorCode.EFFECT_UNKNOWN and not exc.value.retryable
    with fx.engine.begin() as conn:
        mark_unknown(conn, fx.tenant, step)
    result = service.reconcile(request)
    assert result.observation == "provider_evidence" and result.response_ref is None
    fx.remove(source)
    with pytest.raises(DomainError):
        service.reconcile(request)
    assert len(calls) == 1
