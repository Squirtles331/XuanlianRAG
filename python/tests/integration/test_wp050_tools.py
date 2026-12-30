"""WP-050 对接专用 PG 的注册、发布、授权和撤权回归。

复用 WP-019 的虚构身份、审批及真实授权表，仅预检调用，不运行外部连接器。
"""

import os
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from industrial_ai.bootstrap.app import create_app
from industrial_ai.bootstrap.settings import Settings
from industrial_ai.capabilities.tools.contracts import (
    AddRevision,
    BindRelease,
    Change,
    CreateTool,
    Selected,
)
from industrial_ai.capabilities.tools.service import ToolRegistry
from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.platform.security.contracts import Action
from tests.integration.test_wp019_registry import _RegistryFixture
from tests.integration.test_wp019_registry import fx as fx
from tests.unit.test_wp050_tools import call, catalog, sample_connector

pytestmark = pytest.mark.integration


def test_application_catalog_cannot_invoke_or_cross_project(fx):
    """真实应用内仅暴露已审核目录管理，不根据客户端命令注册执行器。

    项目权限撤销会影响原有幂等键和目录查询。
    """
    entry = sample_connector()
    settings = Settings(
        _env_file=None, environment="test", database_url=os.environ["INDUSTRIAL_TEST_PG_URL"]
    )
    app = create_app(settings, agent_access=fx.authenticate, tool_catalog=catalog(entry))
    with TestClient(app, headers={"Authorization": "Bearer " + fx.jti}) as client:
        target = "/api/v1/tools"
        payload = {"tool_key": entry.tool_key}
        headers = {"Idempotency-Key": "catalog-create"}
        result = client.post(target, headers=headers, json=payload)
        assert result.status_code == 201
        assert client.post(target, headers=headers, json=payload).json() == result.json()
        assert not client.get(target).json()["items"]
        assert (
            client.post(target, headers=headers, json={**payload, "executor": "x"}).status_code
            == 422
        )
        assert (
            client.post(target + "/" + result.json()["tool_id"] + "/invoke", json={}).status_code
            == 404
        )
        fx.remove(fx.project)
        assert client.post(target, headers=headers, json=payload).status_code == 403
        assert client.get(target).status_code == 403


def test_acl_versions_and_replay(fx: _RegistryFixture) -> None:
    """注册和修订在重放时不重复写入，项目授权不代替工具 ACL。

    连接器被撤权后，即使工具还在也不得提供审批材料。
    """
    entry = sample_connector()
    service = ToolRegistry(fx.engine, fx.access, catalog(entry), releases=fx.m04)
    data = CreateTool(tool_key=entry.tool_key)
    info = service.create(data, "create")
    assert service.create(data, "create") == info
    assert not service.list_tools().items
    with pytest.raises(DomainError) as conflict:
        service.create(CreateTool(tool_key="different"), "create")
    assert conflict.value.code == ErrorCode.VERSION_CONFLICT
    fx.grant(info.tool_id)
    assert service.list_tools().items == (info,)
    data2 = AddRevision(expected_revision=info.row_version, spec=entry.spec)
    with pytest.raises(DomainError):
        service.revise(info.tool_id, data2, "v1")
    fx.grant(entry.spec.connector_id)
    first = service.revise(info.tool_id, data2, "v1")
    assert first.version == 1
    assert service.revise(info.tool_id, data2, "v1") == first
    with pytest.raises(DomainError) as stale:
        service.revise(info.tool_id, data2, "stale")
    assert stale.value.code == ErrorCode.VERSION_CONFLICT
    template = service.validate(info.tool_id, Selected(version=1))
    assert template.config["classification"] == entry.spec.classification.value
    assert template.config["input_schema"] == entry.spec.input_schema
    fx.remove(entry.spec.connector_id)
    with pytest.raises(DomainError):
        service.validate(info.tool_id, Selected(version=1))
    with pytest.raises(DomainError) as revoked:
        service.revise(info.tool_id, data2, "v1")
    assert revoked.value.code == ErrorCode.ACL_DENIED


def test_pinned_release_and_revocation(fx: _RegistryFixture) -> None:
    """发布只关联经批准的原始清单，撤销后旧固定版本不能恢复执行。

    调用准入授权端口仅针对虚构夹具和当前参数开启，不产生外部副作用。
    """
    entry = sample_connector()
    store = catalog(entry)
    service = ToolRegistry(fx.engine, fx.access, store, releases=fx.m04)
    info = service.create(CreateTool(tool_key=entry.tool_key), "create")
    fx.grant(info.tool_id)
    fx.grant(entry.spec.connector_id)
    revision = service.revise(
        info.tool_id, AddRevision(expected_revision=1, spec=entry.spec), "add"
    )
    template = service.validate(info.tool_id, Selected(version=1))
    manifest = fx.manifest(template.model_dump(mode="json"))
    request = BindRelease(expected_revision=revision.row_version, version=1, manifest_id=manifest)
    linked = service.bind(info.tool_id, request, "publish")
    assert service.bind(info.tool_id, request, "publish") == linked
    with fx.engine.begin() as conn:
        approved = fx.m04.resolve_published(manifest, conn=conn)
        service.require_description(conn, approved)
    agent_release = fx.manifest(
        {
            "resource_kind": "agent",
            "resource_key": "fixture",
            "version": "1",
            "config": {"label": "fixture"},
            "dependencies": [
                {"resource_kind": "tool", "resource_key": entry.tool_key, "required_version": "1"}
            ],
        }
    )
    invocation = call(
        tenant_id=fx.tenant,
        project_id=fx.project,
        principal_id=fx.actor,
        trace_id=fx.access.trace_id,
        release_id=agent_release,
    )
    with pytest.raises(DomainError) as disabled:
        service.admit(invocation)
    assert disabled.value.code == ErrorCode.NODE_DISABLED
    authorized = ToolRegistry(
        fx.engine,
        fx.access,
        store,
        releases=fx.m04,
        authorize_call=lambda _conn, _access, c, binding, m: (
            c == invocation and binding == entry and m.manifest_id == manifest
        ),
    )
    assert authorized.admit(invocation).manifest_id == manifest
    with pytest.raises(DomainError):
        authorized.admit(invocation.model_copy(update={"budget_ref": uuid4()}))
    service.revoke(info.tool_id, Change(version=1, expected_revision=linked.row_version), "stop")
    with pytest.raises(DomainError) as revoked:
        authorized.admit(invocation)
    assert revoked.value.code == ErrorCode.REVOKED
    with fx.engine.begin() as conn, pytest.raises(DomainError) as hidden:
        service.require_description(conn, fx.m04.resolve_published(manifest, conn=conn))
    assert hidden.value.code == ErrorCode.REVOKED
    with pytest.raises(DomainError):
        service.bind(info.tool_id, request, "publish")


@pytest.mark.security
@pytest.mark.parametrize(
    "scope", ["project", "connector", "tool", "caller", "release", "wrong_kind", "stale"]
)
def test_candidate_write_requires_full_live_scope(fx: _RegistryFixture, scope: str) -> None:
    """只有项目、工具、连接器和固定的智能体发布全部允许时才提供候选写准入。

    各场景只撤销一项实际权限。登记、准入和撤销始终在本次独立测试租户内执行，
    不发送请求、不创建真实业务数据。
    """
    sample = sample_connector()
    entry = sample.model_copy(
        update={
            "spec": sample.spec.model_copy(update={"risk": "candidate_write"}),
            "target_digest": None,
        }
    )
    service = ToolRegistry(
        fx.engine,
        fx.access,
        catalog(entry),
        releases=fx.m04,
        authorize_call=lambda _conn, _access, c, binding, m: (
            c == invocation and binding == entry and m.manifest_id == manifest
        ),
    )
    info = service.create(CreateTool(tool_key=entry.tool_key), "candidate")
    fx.grant(info.tool_id)
    fx.grant(entry.spec.connector_id)
    revision = service.revise(
        info.tool_id, AddRevision(expected_revision=1, spec=entry.spec), "revision"
    )
    template = service.validate(info.tool_id, Selected(version=1))
    manifest = fx.manifest(template.model_dump(mode="json"))
    service.bind(
        info.tool_id,
        BindRelease(expected_revision=revision.row_version, version=1, manifest_id=manifest),
        "publish",
    )
    caller = fx.manifest(
        {
            "resource_kind": "workflow" if scope == "wrong_kind" else "agent",
            "resource_key": "entry",
            "version": "1",
            "config": {"label": "fixture"},
            "dependencies": [
                {"resource_kind": "tool", "resource_key": entry.tool_key, "required_version": "1"}
            ],
        }
    )
    invocation = call(
        tenant_id=fx.tenant,
        project_id=fx.project,
        principal_id=fx.actor,
        trace_id=fx.access.trace_id,
        release_id=caller,
    )
    if scope != "wrong_kind":
        assert service.admit(invocation).connector == entry
        if scope == "stale":
            with fx.engine.begin() as conn:
                stored = fx.m04.resolve_published(manifest, conn=conn)
                service.require_description(conn, stored)
            fx.m04.revoke(manifest)
            with pytest.raises(DomainError), fx.engine.begin() as conn:
                service.require_description(conn, stored)
            with pytest.raises(DomainError):
                service.admit(invocation)
            return
        subject = {
            "project": fx.project,
            "tool": info.tool_id,
            "connector": entry.spec.connector_id,
            "caller": caller,
            "release": manifest,
        }[scope]
        fx.remove(subject)
        fx.grant(
            subject,
            [Action.READ] if scope in {"caller", "release"} else [Action.READ, Action.EXECUTE],
        )
    with pytest.raises(DomainError) as denied:
        service.admit(invocation)
    assert denied.value.code == ErrorCode.ACL_DENIED
