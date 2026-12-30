"""WP-051 专用数据库内的真实意图、首次发起与只读对账。

使用虚构租户、真实 M04/M09 和本地业务合同，不访问外部网络。
"""

from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Event, Thread
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import httpx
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
from industrial_ai.platform.security.contracts import Action
from industrial_ai.runtime.task_engine.effects import commit_effect, mark_unknown, record_intent
from industrial_ai.runtime.task_engine.leases import Effect, Output
from tests.integration.test_wp019_registry import fx as fx
from tests.unit.test_wp050_tools import call, catalog, sample_connector

pytestmark = pytest.mark.integration


def _register(fx, submit, lookup=None, *, registered=None, system="ERP", timeout_ms=10000):
    """登记虚构业务工具并锁定真实 M09 意图。

    本地回执读取仅面向本用例的合成租户和固定步骤。
    """
    item = registered or sample_connector()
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
            [Adapter(system, item, submit, lookup, timeout_ms)] if submit else [],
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


@pytest.fixture
def local_api(fx):
    """为每个测试绑定独占回环 HTTP 服务，禁止使用环境代理或外部地址。

    只允许库存查询和按动作键查证。业务结果及请求历史仅在本次合成夹具中保存，
    超时由等待客户端实际放弃读取产生，测试退出时释放监听线程。
    """
    source = uuid4()
    fx.grant(source)
    records = {}
    requests = []
    release = Event()
    flags = {"mode": "ok"}

    class InventoryHandler(BaseHTTPRequestHandler):
        """合成企业端的两个只读合同。

        服务没有写操作和重定向目标解析，不记录查询串与认证信息。
        """

        def log_message(self, format, *args):
            """关闭请求内容日志。

            测试仅保留方法、固定路径和动作键供断言。
            """
            return None

        def do_GET(self):
            """按固定操作接收请求，回查不重新执行业务。

            将业务服务收到的内容与待核对键关联，超时场景仍保留已处理的记录。
            """
            target = urlsplit(self.path)
            key = self.headers["Idempotency-Key"]
            requests.append((self.command, target.path, key))
            if target.path == "/inventory":
                if flags["mode"] == "unavailable":
                    self.send_error(503, "private-provider-message")
                    return
                arguments = {"part_id": parse_qs(target.query, strict_parsing=True)["part_id"][0]}
                records[key] = BusinessResponse(
                    effect_key=key,
                    arguments_digest=fingerprint(arguments),
                    source_ref=source,
                    source_version="1",
                    classification="D2_internal",
                    payload=arguments,
                )
                if flags["mode"] == "slow":
                    release.wait(5)
                    return
            elif target.path != "/receipt" or target.query or key not in records:
                self.send_error(404)
                return
            body = records[key].model_dump_json().encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    with ThreadingHTTPServer(("127.0.0.1", 0), InventoryHandler) as server:
        origin = f"http://127.0.0.1:{server.server_port}"
        item = sample_connector().model_copy(update={"target_digest": fingerprint(origin)})
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        thread.start()
        try:
            with httpx.Client(base_url=origin, trust_env=False, follow_redirects=False) as client:

                def submit(req):
                    """只发送登记的库存操作，忽略任何来自业务参数的寻址信息。

                    截止时间由工具服务分配。第三方失败不得被解释为有效业务结果。
                    """
                    assert req.operation == "stock"
                    response = client.get(
                        "/inventory",
                        params={"part_id": req.arguments["part_id"]},
                        headers={"Idempotency-Key": req.effect_key},
                        timeout=req.timeout_ms / 1000,
                    )
                    response.raise_for_status()
                    return BusinessResponse.model_validate_json(response.content)

                def lookup(key, timeout):
                    """使用原始稳定键向只读回执端查证。

                    无记录时明确返回未确认，禁止回调库存接口。
                    """
                    response = client.get(
                        "/receipt",
                        headers={"Idempotency-Key": key},
                        timeout=timeout / 1000,
                    )
                    if response.status_code == 404:
                        return None
                    response.raise_for_status()
                    return BusinessResponse.model_validate_json(response.content)

                yield item, submit, lookup, flags, requests
        finally:
            release.set()
            server.shutdown()
            thread.join(timeout=3)
            assert not thread.is_alive()


@pytest.mark.parametrize("system", ["MES", "ERP"])
def test_local_http_read_replays_only_original_receipt(fx, local_api, system):
    """TC-051-E2E-2 合成只读接口经真实 HTTP 传输及 PG 事务执行一次。

    业务响应仅是候选。M09 提交后重复对账读取已有回执，不发起第二次请求。
    """
    item, submit, lookup, _, requests = local_api
    service, request, step = _register(fx, submit, lookup, registered=item, system=system)
    result = service.invoke(request)
    assert result.payload == request.arguments
    assert result.arguments_digest == fingerprint(request.arguments)
    assert service.reconcile(request).observation == "unconfirmed"
    output = Output(ref=uuid4(), digest=fingerprint(result.payload))
    fx.grant(output.ref)
    with fx.engine.begin() as conn:
        commit_effect(conn, fx.tenant, step, request.effect_key, output)
    for _ in range(2):
        found = service.reconcile(request)
        assert found.observation == "committed" and found.response_ref == output.ref
    with pytest.raises(DomainError) as repeat:
        service.invoke(request)
    assert repeat.value.code == ErrorCode.EFFECT_UNKNOWN
    assert requests == [("GET", "/inventory", request.effect_key)]


@pytest.mark.security
@pytest.mark.parametrize("mode", ["slow", "unavailable"])
def test_http_unknown_reconciliation_and_live_egress(fx, local_api, mode):
    """真实读取超时或上游 503 后回查必须重新获得出口权限。

    既有业务结果只提供证据，不能替 M09 变更动作状态。重复请求也绝不能重发。
    """
    item, submit, lookup, flags, requests = local_api
    flags["mode"] = mode
    service, request, step = _register(fx, submit, lookup, registered=item, timeout_ms=600)
    with pytest.raises(DomainError) as failure:
        service.invoke(request)
    assert failure.value.code == ErrorCode.EFFECT_UNKNOWN and not failure.value.retryable
    assert "private-provider-message" not in str(failure.value)
    with fx.engine.begin() as conn:
        mark_unknown(conn, fx.tenant, step)
    with pytest.raises(DomainError) as repeat:
        service.invoke(request)
    assert repeat.value.code == ErrorCode.EFFECT_UNKNOWN
    first = service.reconcile(request)
    assert first.observation == ("provider_evidence" if mode == "slow" else "unconfirmed")
    assert first.response_ref is None
    assert service.reconcile(request) == first
    expected = [("GET", "/inventory", request.effect_key)] + [
        ("GET", "/receipt", request.effect_key)
    ] * 2
    assert requests == expected
    fx.remove(item.spec.connector_id)
    fx.grant(item.spec.connector_id, [Action.READ, Action.EXECUTE])
    with pytest.raises(DomainError) as denied:
        service.reconcile(request)
    assert denied.value.code == ErrorCode.ACL_DENIED
    assert requests == expected
    with fx.engine.connect() as conn:
        assert (
            conn.scalar(
                text("""
            SELECT effect_status FROM execution_receipt WHERE tenant_id=:tenant AND step_id=:step
        """),
                dict(tenant=fx.tenant, step=step),
            )
            == "unknown"
        )


def test_missing_adapter_blocks_dispatch_registration(fx):
    """未安装真实或测试适配器时拒绝发起。

    保留原 M09 意图，不制造出站登记、伪造结果或创建虚构来源。
    """
    service, request, _ = _register(fx, None)
    with pytest.raises(DomainError) as denied:
        service.invoke(request)
    assert denied.value.code == ErrorCode.NODE_DISABLED
    with fx.engine.connect() as conn:
        assert (
            conn.scalar(
                text("SELECT count(*) FROM tool_invocation_ref WHERE tenant_id=:tenant"),
                dict(tenant=fx.tenant),
            )
            == 0
        )
