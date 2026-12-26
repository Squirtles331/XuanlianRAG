"""DS-0058 STEP-036 WP-018 R3 终验（源 DS-0048/DS-0043）· OFFLINE：TC-018-POS / TC-018-NEG。

A16 独立编写：期望值取自冻结规格 M04-R01/R02、specs/contracts/05 与
execution/TEST_CASES.json，不复制 A13 自测断言。全部离线执行（无网络、
无真实 PG/Redis/模型）；覆盖 config schema/revision 正向链、全传递依赖固定、
逐 Agent 灰度与影响分析、回滚、在途固定、CAS 反例、审批有效期/digest 漂移、
撤销不可复活、权限活检 fail-closed 与 TypedError 可诊断性。
"""

import sys
from datetime import timedelta
from pathlib import Path
from uuid import uuid4

import pytest

from industrial_ai.contracts.clock import FrozenClock
from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.platform.releases import (
    ManifestDependency,
    ReleaseError,
    ReleaseService,
    ReleaseState,
    RolloutState,
    closure_digest,
)

_UNIT_DIR = Path(__file__).resolve().parent
if str(_UNIT_DIR) not in sys.path:
    sys.path.insert(0, str(_UNIT_DIR))

from _wp018_verify_support import (  # noqa: E402
    VERIFY_APPROVER,
    VERIFY_NOW,
    make_config_revision,
    make_dependency,
    make_manifest,
    make_open_schema,
    make_schema,
    make_tenant,
    publish_manifest,
)

pytestmark = pytest.mark.unit


def _published(
    service: ReleaseService,
    tenant,
    *,
    kind: str = "workflow",
    key: str = "verify-main",
    version: str = "1.0.0",
    deps: tuple[ManifestDependency, ...] = (),
    **extra: object,
):
    """对独立夹具清单执行完整发布并返回 PUBLISHED 清单。

    参数:
        service: 发布服务（内存实现）。
        tenant: 独立验证租户。
        kind/key/version: 资源种类、键与版本。
        deps: 直接依赖声明。
        extra: 追加字段（schema_ref/capabilities 等）。
    返回:
        ReleaseManifest: 发布后的权威清单。
    """
    manifest = make_manifest(tenant, kind=kind, key=key, version=version, deps=tuple(deps), **extra)
    published, _binding = publish_manifest(service, manifest)
    return published


# ----------------------------------------------------------------------
# TC-018-POS：正向全链
# ----------------------------------------------------------------------
def test_tc018_pos_config_revision_schema_validate_approve_publish_resolve() -> None:
    """TC-018-POS：config schema→revision→验证→审批→发布→解析正向全链。

    独立断言 schema 绑定、内容/审批 digest、row_version 递增与白名单覆盖
    只作用于副本；任一环节失败都不得产生假成功。
    """
    tenant = make_tenant()
    service = ReleaseService(clock=FrozenClock(VERIFY_NOW))
    schema = service.register_config_schema(tenant, make_schema())
    assert schema.schema_ref() == "a16-verify-agent-config@1"

    saved = service.save_config_revision(make_config_revision(tenant))
    assert saved.state == ReleaseState.DRAFT
    assert saved.row_version == 1
    assert saved.content_digest == saved.compute_digest()
    assert saved.schema_id is None
    assert saved.approved_digest is None

    validated = service.validate_config_revision(
        saved.revision_id, schema.schema_id, schema.version
    )
    assert validated.state == ReleaseState.VALIDATED
    assert validated.row_version == 2
    assert validated.schema_id == schema.schema_id
    assert validated.schema_version == schema.version
    assert validated.schema_digest == schema.compute_digest()

    expires_at = VERIFY_NOW + timedelta(hours=2)
    approved = service.approve_config_revision(
        validated.revision_id, VERIFY_APPROVER, expires_at, VERIFY_NOW
    )
    assert approved.state == ReleaseState.APPROVED
    assert approved.row_version == 3
    assert approved.approved_by == VERIFY_APPROVER
    assert approved.approved_digest == approved.content_digest == approved.compute_digest()
    assert approved.approved_at == VERIFY_NOW
    assert approved.approval_expires_at == expires_at

    binding = service.publish_config_revision(
        approved.revision_id, expected_row_version=0, now=VERIFY_NOW
    )
    assert binding.tenant_id == tenant
    assert binding.config_key == "verify-config"
    assert binding.revision_id == saved.revision_id
    assert binding.revision_digest == approved.content_digest
    assert binding.row_version == 1

    published = service.resolve_config(tenant, "verify-config")
    assert published.revision_id == saved.revision_id
    assert published.state == ReleaseState.PUBLISHED
    assert published.row_version == 4
    assert published.content_digest == published.compute_digest()

    # 白名单私有覆盖只返回副本，不修改基线配置对象。
    base = dict(saved.config)
    accepted = service.validate_local_overrides(
        tenant,
        schema.schema_id,
        schema.version,
        {"display_name": "Localized", "mode": "balanced"},
    )
    assert accepted == {"display_name": "Localized", "mode": "balanced"}
    merged = service.apply_local_overrides(
        tenant, schema.schema_id, schema.version, base, {"max_steps": 9}
    )
    assert merged == {**base, "max_steps": 9}
    assert merged["display_name"] == base["display_name"]
    assert base == saved.config


def test_tc018_pos_transitive_closure_pins_all_release_categories() -> None:
    """TC-018-POS：发布固定全部传递依赖（八类资源）及其版本/ID/hash。

    根 workflow 经三张中间层清单间接依赖全部资源；闭包去重、稳定排序、
    摘要一致，并由 resolve_active 重解析通过（hash/schema/能力匹配）。
    """
    tenant = make_tenant()
    service = ReleaseService(clock=FrozenClock(VERIFY_NOW))
    service.register_config_schema(tenant, make_open_schema("a16-prompt", "1"))

    agent = _published(service, tenant, kind="agent_revision", key="verify-agent")
    evaluation = _published(service, tenant, kind="evaluation_profile", key="verify-eval")
    kb_generation = _published(service, tenant, kind="knowledge_generation", key="verify-kb-gen")
    strategy = _published(service, tenant, kind="strategy", key="verify-strategy")
    tool = _published(service, tenant, kind="tool", key="verify-tool")
    node_executor = _published(service, tenant, kind="node_executor", key="verify-node-exec")
    prompt = _published(
        service,
        tenant,
        kind="prompt_revision",
        key="verify-prompt",
        deps=(
            make_dependency("verify-agent", kind="agent_revision"),
            make_dependency("verify-eval", kind="evaluation_profile"),
            make_dependency("verify-kb-gen", kind="knowledge_generation"),
        ),
        capabilities=("prompt-v1",),
        schema_ref="a16-prompt@1",
    )
    model = _published(
        service,
        tenant,
        kind="model_profile",
        key="verify-model",
        deps=(
            make_dependency("verify-tool", kind="tool"),
            make_dependency("verify-node-exec", kind="node_executor"),
            make_dependency("verify-strategy", kind="strategy"),
        ),
        capabilities=("model-v1",),
    )

    root = make_manifest(
        tenant,
        key="verify-main",
        deps=(
            make_dependency(
                "verify-prompt",
                kind="prompt_revision",
                compatible_major=1,
                required_capabilities=("prompt-v1",),
                required_schema="a16-prompt@1",
            ),
            make_dependency(
                "verify-model",
                kind="model_profile",
                compatible_major=1,
                required_capabilities=("model-v1",),
            ),
        ),
        required_capabilities=("prompt-v1", "model-v1"),
    )
    saved = service.save(root)
    draft_digest = saved.content_digest
    validated = service.validate(saved.manifest_id)
    approved = service.approve(validated.manifest_id, VERIFY_APPROVER, None, VERIFY_NOW)
    service.publish(approved.manifest_id, now=VERIFY_NOW)
    published = service.get(approved.manifest_id)

    pinned = published.pinned_closure
    expected_kinds = {
        "agent_revision",
        "evaluation_profile",
        "knowledge_generation",
        "strategy",
        "tool",
        "node_executor",
        "prompt_revision",
        "model_profile",
    }
    assert {p.resource_kind for p in pinned} == expected_kinds
    assert len(pinned) == 8
    targets = {
        "agent_revision": agent,
        "evaluation_profile": evaluation,
        "knowledge_generation": kb_generation,
        "strategy": strategy,
        "tool": tool,
        "node_executor": node_executor,
        "prompt_revision": prompt,
        "model_profile": model,
    }
    for item in pinned:
        target = targets[item.resource_kind]
        assert item.version == target.version == "1.0.0"
        assert item.manifest_id == target.manifest_id
        assert item.content_digest == target.content_digest
        assert len(item.content_digest) == 64
        assert set(item.content_digest) <= set("0123456789abcdef")
    assert list(pinned) == sorted(
        pinned, key=lambda p: (p.resource_kind, p.resource_key, p.version)
    )
    assert published.closure_digest == closure_digest(pinned)
    assert published.content_digest == published.compute_digest()
    assert published.content_digest != draft_digest
    assert service.resolve_active(tenant, "workflow", "verify-main").manifest_id == (
        published.manifest_id
    )


def test_tc018_pos_pause_resume_rollback_and_inflight_pin_chain() -> None:
    """TC-018-POS：发布→暂停/恢复→逐 Agent 绑定→在途固定→回滚→撤销全链。

    独立断言每次绑定切换的目标版本/摘要/行版本，撤销前在途固定不漂移，
    撤销后固定引用立即 REVOKED。
    """
    tenant = make_tenant()
    service = ReleaseService(clock=FrozenClock(VERIFY_NOW))
    v1 = _published(service, tenant, version="1.0.0")
    v2 = _published(service, tenant, version="2.0.0")
    assert service.resolve_active(tenant, "workflow", "verify-main").manifest_id == (v2.manifest_id)

    suspended = service.suspend(v2.manifest_id)
    assert suspended.state == ReleaseState.SUSPENDED
    with pytest.raises(ReleaseError) as exc_suspended:
        service.resolve_active(tenant, "workflow", "verify-main")
    assert exc_suspended.value.code == ErrorCode.VERSION_CONFLICT
    assert "暂停" in exc_suspended.value.message
    resumed = service.resume(v2.manifest_id)
    assert resumed.state == ReleaseState.PUBLISHED
    assert service.resolve_active(tenant, "workflow", "verify-main").manifest_id == (v2.manifest_id)

    agent_binding = service.opt_in_agent(
        tenant,
        "verify-pin-agent",
        "workflow",
        "verify-main",
        v2.manifest_id,
        now=VERIFY_NOW,
    )
    assert agent_binding.manifest_id == v2.manifest_id
    assert agent_binding.row_version == 1
    run_id = uuid4()
    pinned = service.pin_for_run(
        tenant, run_id, "verify-pin-agent", "workflow", "verify-main", now=VERIFY_NOW
    )
    assert pinned.manifest_id == v2.manifest_id
    assert pinned.content_digest == v2.content_digest

    service.suspend(v2.manifest_id)
    with pytest.raises(ReleaseError) as exc_pin_suspended:
        service.resolve_for_run(tenant, run_id, "workflow", "verify-main")
    assert exc_pin_suspended.value.code == ErrorCode.VERSION_CONFLICT
    service.resume(v2.manifest_id)

    rolled = service.rollback(
        tenant,
        "workflow",
        "verify-main",
        "1.0.0",
        expected_row_version=2,
        now=VERIFY_NOW,
    )
    assert rolled.manifest_id == v1.manifest_id
    assert rolled.manifest_digest == v1.content_digest
    assert rolled.row_version == 3
    assert service.resolve_active(tenant, "workflow", "verify-main").manifest_id == (v1.manifest_id)
    # 在途固定不随租户级回滚漂移；撤销后立即拒绝。
    assert service.resolve_for_run(tenant, run_id, "workflow", "verify-main").manifest_id == (
        v2.manifest_id
    )
    service.revoke(v2.manifest_id)
    with pytest.raises(ReleaseError) as exc_pin_revoked:
        service.resolve_for_run(tenant, run_id, "workflow", "verify-main")
    assert exc_pin_revoked.value.code == ErrorCode.REVOKED
    assert service.resolve_active(tenant, "workflow", "verify-main").manifest_id == (v1.manifest_id)


# ----------------------------------------------------------------------
# TC-018-NEG：反例与故障
# ----------------------------------------------------------------------
def test_tc018_neg_missing_references_refused_without_partial_write() -> None:
    """TC-018-NEG：缺失直接/传递依赖与未注册 schema 均明确失败且无部分写入。

    断言错误码、可诊断 message、correlation_id 与失败后状态不变；未知
    清单 ID 同样返回可诊断 TypedError。
    """
    tenant = make_tenant()
    service = ReleaseService(clock=FrozenClock(VERIFY_NOW))
    missing = make_manifest(
        tenant,
        key="verify-missing-parent",
        deps=(make_dependency("verify-absent-model"),),
    )
    saved = service.save(missing)
    before = saved.content_digest
    with pytest.raises(ReleaseError) as exc:
        service.validate(saved.manifest_id, correlation_id="a16-missing-1")
    error = exc.value
    assert isinstance(error, DomainError)
    assert error.code == ErrorCode.VERSION_CONFLICT
    assert "缺失" in error.message
    assert "verify-absent-model" in error.message
    assert error.retryable is False
    assert error.correlation_id == "a16-missing-1"
    assert error.to_problem()["correlation_id"] == "a16-missing-1"
    after = service.get(saved.manifest_id)
    assert after.state == ReleaseState.DRAFT
    assert after.row_version == saved.row_version == 1
    assert after.pinned_closure == ()
    assert after.closure_digest == ""
    assert after.content_digest == before
    assert service.get_active_binding(tenant, "workflow", "verify-missing-parent") is None
    with pytest.raises(ReleaseError) as exc_approve:
        service.approve(saved.manifest_id, VERIFY_APPROVER, None, VERIFY_NOW)
    assert exc_approve.value.code == ErrorCode.VERSION_CONFLICT
    with pytest.raises(ReleaseError) as exc_publish:
        service.publish(saved.manifest_id, now=VERIFY_NOW)
    assert exc_publish.value.code == ErrorCode.APPROVAL_REQUIRED

    valid = service.save(make_manifest(tenant, key="verify-missing-schema"))
    with pytest.raises(ReleaseError) as exc_schema:
        service.validate(valid.manifest_id, schema=make_schema())
    assert exc_schema.value.code == ErrorCode.MODEL_SCHEMA_INVALID
    assert "schema" in exc_schema.value.message
    with pytest.raises(ReleaseError) as exc_get:
        service.get(uuid4())
    assert exc_get.value.code == ErrorCode.VERSION_CONFLICT

    # 传递依赖缺失（白盒模拟存储行丢失）：已发布闭包必须重解析并拒发。
    leaf = _published(service, tenant, kind="model", key="verify-leaf")
    mid = _published(
        service,
        tenant,
        kind="model",
        key="verify-mid",
        deps=(make_dependency("verify-leaf"),),
    )
    top = _published(service, tenant, key="verify-top", deps=(make_dependency("verify-mid"),))
    service._manifests.pop(leaf.manifest_id)
    with pytest.raises(ReleaseError) as exc_deep:
        service.resolve_active(tenant, "workflow", "verify-top")
    assert exc_deep.value.code == ErrorCode.VERSION_CONFLICT
    assert "缺失" in exc_deep.value.message
    assert "verify-leaf" in exc_deep.value.message
    _ = (mid, top)


def test_tc018_neg_dependency_cycles_self_two_and_three_node_refused() -> None:
    """TC-018-NEG：自环、两节点环与三节点环均以 VERSION_CONFLICT 拒绝。

    环检测不被上游草稿的"未发布"状态掩盖；失败后清单保持 DRAFT 不产生
    任何绑定或闭包写入。
    """
    tenant = make_tenant()
    service = ReleaseService(clock=FrozenClock(VERIFY_NOW))
    self_loop = service.save(
        make_manifest(
            tenant, kind="model", key="verify-self", deps=(make_dependency("verify-self"),)
        )
    )
    with pytest.raises(ReleaseError) as exc_self:
        service.validate(self_loop.manifest_id)
    assert exc_self.value.code == ErrorCode.VERSION_CONFLICT
    assert "循环" in exc_self.value.message
    assert service.get(self_loop.manifest_id).state == ReleaseState.DRAFT

    a = service.save(
        make_manifest(tenant, kind="model", key="verify-a", deps=(make_dependency("verify-b"),))
    )
    b = service.save(
        make_manifest(tenant, kind="model", key="verify-b", deps=(make_dependency("verify-a"),))
    )
    with pytest.raises(ReleaseError) as exc_two:
        service.validate(a.manifest_id)
    assert exc_two.value.code == ErrorCode.VERSION_CONFLICT
    assert "循环" in exc_two.value.message

    x = service.save(
        make_manifest(tenant, kind="model", key="verify-x", deps=(make_dependency("verify-y"),))
    )
    y = service.save(
        make_manifest(tenant, kind="model", key="verify-y", deps=(make_dependency("verify-z"),))
    )
    z = service.save(
        make_manifest(tenant, kind="model", key="verify-z", deps=(make_dependency("verify-x"),))
    )
    with pytest.raises(ReleaseError) as exc_three:
        service.validate(x.manifest_id)
    assert exc_three.value.code == ErrorCode.VERSION_CONFLICT
    assert "循环" in exc_three.value.message
    assert service.get(x.manifest_id).state == ReleaseState.DRAFT
    assert service.get_active_binding(tenant, "model", "verify-x") is None
    _ = (b, y, z)


def test_tc018_neg_incompatible_major_schema_capability_refused() -> None:
    """TC-018-NEG：主版本/schema/能力/清单级能力任一不兼容即拒绝验证。

    每个不兼容维度独立断言错误码与诊断信息；匹配约束的正向对照成功，
    证明不是无条件拒绝。
    """
    tenant = make_tenant()
    service = ReleaseService(clock=FrozenClock(VERIFY_NOW))
    service.register_config_schema(tenant, make_open_schema("a16-llm-api", "2"))
    dependency_manifest = _published(
        service,
        tenant,
        kind="model",
        key="verify-llm",
        version="2.4.0",
        schema_ref="a16-llm-api@2",
        capabilities=("chat", "tool-call"),
    )
    cases = (
        ("major", make_dependency("verify-llm", "2.4.0", compatible_major=1), "主版本"),
        (
            "schema",
            make_dependency("verify-llm", "2.4.0", required_schema="a16-llm-api@1"),
            "schema",
        ),
        (
            "capability",
            make_dependency("verify-llm", "2.4.0", required_capabilities=("embed",)),
            "能力",
        ),
    )
    for label, dependency, token in cases:
        parent = service.save(
            make_manifest(tenant, key=f"verify-incompat-{label}", deps=(dependency,))
        )
        with pytest.raises(ReleaseError) as exc:
            service.validate(parent.manifest_id)
        assert exc.value.code == ErrorCode.VERSION_CONFLICT, label
        assert token in exc.value.message, label
        assert service.get(parent.manifest_id).state == ReleaseState.DRAFT
        assert service.get_active_binding(tenant, "workflow", f"verify-incompat-{label}") is None

    missing_cap = service.save(
        make_manifest(
            tenant,
            key="verify-incompat-manifest-cap",
            deps=(make_dependency("verify-llm", "2.4.0"),),
            required_capabilities=("embed",),
        )
    )
    with pytest.raises(ReleaseError) as exc_cap:
        service.validate(missing_cap.manifest_id)
    assert exc_cap.value.code == ErrorCode.VERSION_CONFLICT
    assert "能力" in exc_cap.value.message

    compatible = service.save(
        make_manifest(
            tenant,
            key="verify-compatible",
            deps=(
                make_dependency(
                    "verify-llm",
                    "2.4.0",
                    compatible_major=2,
                    required_schema="a16-llm-api@2",
                    required_capabilities=("chat",),
                ),
            ),
        )
    )
    validated = service.validate(compatible.manifest_id)
    assert validated.state == ReleaseState.VALIDATED

    wrong_major = service.save(make_manifest(tenant, key="verify-wrong-major", version="3.0.0"))
    with pytest.raises(ReleaseError) as exc_major:
        service.validate(wrong_major.manifest_id, expected_major=1)
    assert exc_major.value.code == ErrorCode.VERSION_CONFLICT
    assert "主版本" in exc_major.value.message
    _ = dependency_manifest


def test_tc018_neg_unvalidated_expired_and_digest_drifted_approval_refused() -> None:
    """TC-018-NEG：未验证不能审批/发布；过期（含边界）与 digest 漂移拒发。

    独立断言审批有效期边界（expires_at <= now）、父清单内容漂移与依赖闭包
    漂移均以 APPROVAL_REQUIRED 拒绝，且失败后不写活跃绑定。
    """
    tenant = make_tenant()
    service = ReleaseService(clock=FrozenClock(VERIFY_NOW))
    draft = service.save(make_manifest(tenant, key="verify-approval-draft"))
    with pytest.raises(ReleaseError) as exc_approve:
        service.approve(draft.manifest_id, VERIFY_APPROVER, None, VERIFY_NOW)
    assert exc_approve.value.code == ErrorCode.VERSION_CONFLICT
    assert "未经验证" in exc_approve.value.message
    with pytest.raises(ReleaseError) as exc_publish:
        service.publish(draft.manifest_id, now=VERIFY_NOW)
    assert exc_publish.value.code == ErrorCode.APPROVAL_REQUIRED

    def _approved_with(key: str, expires_at):
        """为指定键构造一份已审批清单（审批有效期可定制）。"""
        saved = service.save(make_manifest(tenant, key=key))
        validated = service.validate(saved.manifest_id)
        return service.approve(validated.manifest_id, VERIFY_APPROVER, expires_at, VERIFY_NOW)

    past = _approved_with("verify-approval-past", VERIFY_NOW - timedelta(seconds=1))
    with pytest.raises(ReleaseError) as exc_past:
        service.publish(past.manifest_id, now=VERIFY_NOW)
    assert exc_past.value.code == ErrorCode.APPROVAL_REQUIRED
    assert "过期" in exc_past.value.message
    assert service.get(past.manifest_id).state == ReleaseState.APPROVED
    assert service.get_active_binding(tenant, "workflow", "verify-approval-past") is None

    exact = _approved_with("verify-approval-exact", VERIFY_NOW)
    with pytest.raises(ReleaseError) as exc_exact:
        service.publish(exact.manifest_id, now=VERIFY_NOW)
    assert exc_exact.value.code == ErrorCode.APPROVAL_REQUIRED
    assert "过期" in exc_exact.value.message

    short = _approved_with("verify-approval-short", VERIFY_NOW + timedelta(seconds=30))
    with pytest.raises(ReleaseError) as exc_short:
        service.publish(short.manifest_id, now=VERIFY_NOW + timedelta(seconds=31))
    assert exc_short.value.code == ErrorCode.APPROVAL_REQUIRED
    assert "过期" in exc_short.value.message

    drift = _approved_with("verify-approval-drift", None)
    service._manifests[drift.manifest_id] = drift.model_copy(update={"config": {"tampered": True}})
    with pytest.raises(ReleaseError) as exc_drift:
        service.publish(drift.manifest_id, now=VERIFY_NOW)
    assert exc_drift.value.code == ErrorCode.APPROVAL_REQUIRED
    assert "不一致" in exc_drift.value.message

    # 依赖内容/摘要变化导致固定闭包漂移：发布前重解析必须拒绝已审批清单。
    other = make_tenant()
    service2 = ReleaseService(clock=FrozenClock(VERIFY_NOW))
    leaf = _published(service2, other, kind="model", key="verify-drift-dep")
    parent = service2.save(
        make_manifest(
            other,
            key="verify-drift-parent",
            deps=(make_dependency("verify-drift-dep"),),
        )
    )
    validated_parent = service2.validate(parent.manifest_id)
    approved_parent = service2.approve(
        validated_parent.manifest_id, VERIFY_APPROVER, None, VERIFY_NOW
    )
    tampered = leaf.model_copy(update={"config": {"stage": "tampered"}})
    tampered = tampered.model_copy(update={"content_digest": tampered.compute_digest()})
    service2._manifests[leaf.manifest_id] = tampered
    with pytest.raises(ReleaseError) as exc_closure:
        service2.publish(approved_parent.manifest_id, now=VERIFY_NOW)
    assert exc_closure.value.code == ErrorCode.APPROVAL_REQUIRED
    assert "闭包" in exc_closure.value.message
    assert service2.get_active_binding(other, "workflow", "verify-drift-parent") is None


def test_tc018_neg_stale_cas_fence_never_overwrites_any_binding() -> None:
    """TC-018-NEG：清单/回滚/Agent 绑定携带过期 row_version 一律 STALE_FENCE。

    失败不得改写绑定、清单状态或行版本；正确 fence 才允许切换。
    """
    tenant = make_tenant()
    service = ReleaseService(clock=FrozenClock(VERIFY_NOW))
    v1 = _published(service, tenant, version="1.0.0")
    first = service.get_active_binding(tenant, "workflow", "verify-main")
    assert first is not None
    assert first.row_version == 1
    assert first.manifest_id == v1.manifest_id

    saved_v2 = service.save(make_manifest(tenant, version="2.0.0"))
    validated_v2 = service.validate(saved_v2.manifest_id)
    approved_v2 = service.approve(validated_v2.manifest_id, VERIFY_APPROVER, None, VERIFY_NOW)
    for stale in (0, 99):
        with pytest.raises(ReleaseError) as exc:
            service.publish(approved_v2.manifest_id, expected_row_version=stale, now=VERIFY_NOW)
        assert exc.value.code == ErrorCode.STALE_FENCE
        assert service.get(approved_v2.manifest_id).state == ReleaseState.APPROVED
        current = service.get_active_binding(tenant, "workflow", "verify-main")
        assert current is not None
        assert current.row_version == 1
        assert current.manifest_id == v1.manifest_id

    second = service.publish(approved_v2.manifest_id, expected_row_version=1, now=VERIFY_NOW)
    assert second.row_version == 2
    assert second.manifest_id == approved_v2.manifest_id

    with pytest.raises(ReleaseError) as exc_rollback:
        service.rollback(
            tenant,
            "workflow",
            "verify-main",
            "1.0.0",
            expected_row_version=1,
            now=VERIFY_NOW,
        )
    assert exc_rollback.value.code == ErrorCode.STALE_FENCE
    current = service.get_active_binding(tenant, "workflow", "verify-main")
    assert current is not None
    assert current.manifest_id == approved_v2.manifest_id
    assert current.row_version == 2
    rolled = service.rollback(
        tenant,
        "workflow",
        "verify-main",
        "1.0.0",
        expected_row_version=2,
        now=VERIFY_NOW,
    )
    assert rolled.manifest_id == v1.manifest_id
    assert rolled.row_version == 3

    agent_binding = service.opt_in_agent(
        tenant,
        "verify-cas-agent",
        "workflow",
        "verify-main",
        v1.manifest_id,
        now=VERIFY_NOW,
    )
    assert agent_binding.row_version == 1
    with pytest.raises(ReleaseError) as exc_optin:
        service.opt_in_agent(
            tenant,
            "verify-cas-agent",
            "workflow",
            "verify-main",
            approved_v2.manifest_id,
            expected_row_version=0,
            now=VERIFY_NOW,
        )
    assert exc_optin.value.code == ErrorCode.STALE_FENCE
    kept = service.get_agent_binding(tenant, "verify-cas-agent", "workflow", "verify-main")
    assert kept is not None
    assert kept.row_version == 1
    assert kept.manifest_id == v1.manifest_id

    with pytest.raises(ReleaseError) as exc_rb_agent:
        service.rollback_agent(
            tenant,
            "verify-cas-agent",
            "workflow",
            "verify-main",
            "2.0.0",
            expected_row_version=99,
            now=VERIFY_NOW,
        )
    assert exc_rb_agent.value.code == ErrorCode.STALE_FENCE
    kept = service.get_agent_binding(tenant, "verify-cas-agent", "workflow", "verify-main")
    assert kept is not None
    assert kept.manifest_id == v1.manifest_id
    moved = service.rollback_agent(
        tenant,
        "verify-cas-agent",
        "workflow",
        "verify-main",
        "2.0.0",
        expected_row_version=1,
        now=VERIFY_NOW,
    )
    assert moved.manifest_id == approved_v2.manifest_id
    assert moved.row_version == 2


def test_tc018_neg_rollout_cas_and_observation_gate_refuse_premature_switch() -> None:
    """TC-018-NEG：观察期未满/灰度 row_version 过期/状态不符均拒绝扩量。

    断言 Agent 绑定与灰度状态在失败后保持原样，只有观察期满且 fence 正确
    才发生唯一一次 CAS 切换。
    """
    tenant = make_tenant()
    service = ReleaseService(clock=FrozenClock(VERIFY_NOW))
    v1 = _published(service, tenant, version="1.0.0")
    agent = "verify-rollout-agent"
    service.opt_in_agent(tenant, agent, "workflow", "verify-main", v1.manifest_id, now=VERIFY_NOW)
    v2 = _published(service, tenant, version="2.0.0")
    rollout = service.start_rollout(
        v2.manifest_id,
        agent,
        traffic_percent=100,
        observation_seconds=120,
        baseline_ref="eval:a16-v1",
        rollback_condition="regression>0.01",
        now=VERIFY_NOW,
    )
    assert rollout.observation_ends_at == VERIFY_NOW + timedelta(seconds=120)
    assert rollout.row_version == 1
    assert rollout.state == RolloutState.OBSERVING

    with pytest.raises(ReleaseError) as exc_early:
        service.complete_rollout(
            rollout.rollout_id,
            expected_row_version=rollout.row_version,
            now=VERIFY_NOW + timedelta(seconds=118),
        )
    assert exc_early.value.code == ErrorCode.VERSION_CONFLICT
    assert "观察期" in exc_early.value.message
    with pytest.raises(ReleaseError) as exc_stale:
        service.complete_rollout(
            rollout.rollout_id,
            expected_row_version=99,
            now=VERIFY_NOW + timedelta(seconds=121),
        )
    assert exc_stale.value.code == ErrorCode.STALE_FENCE

    current = service.get_agent_binding(tenant, agent, "workflow", "verify-main")
    assert current is not None
    assert current.manifest_id == v1.manifest_id
    assert current.row_version == 1
    assert service.get_rollout(rollout.rollout_id).state == RolloutState.OBSERVING

    done = service.complete_rollout(
        rollout.rollout_id,
        expected_row_version=1,
        now=VERIFY_NOW + timedelta(seconds=121),
    )
    assert done.manifest_id == v2.manifest_id
    assert done.row_version == 2
    assert service.get_rollout(rollout.rollout_id).state == RolloutState.COMPLETED
    with pytest.raises(ReleaseError) as exc_again:
        service.complete_rollout(rollout.rollout_id, now=VERIFY_NOW + timedelta(seconds=200))
    assert exc_again.value.code == ErrorCode.VERSION_CONFLICT


def test_tc018_neg_revoked_manifest_cannot_be_resurrected() -> None:
    """TC-018-NEG：撤销的清单版本不可复用/恢复/回滚/再订阅，撤销幂等。

    逐条独立断言 save/resume/rollback/rollback_agent/opt_in_agent/
    start_rollout/resolve_active 的拒绝语义，并确认 v1 的合法回滚不复活 v2。
    """
    tenant = make_tenant()
    service = ReleaseService(clock=FrozenClock(VERIFY_NOW))
    v1 = _published(service, tenant, version="1.0.0")
    v2 = _published(service, tenant, version="2.0.0")
    agent = "verify-revoke-agent"
    service.opt_in_agent(tenant, agent, "workflow", "verify-main", v1.manifest_id, now=VERIFY_NOW)
    revoked = service.revoke(v2.manifest_id)
    assert revoked.state == ReleaseState.REVOKED
    again = service.revoke(v2.manifest_id)
    assert again.state == ReleaseState.REVOKED
    assert again.row_version == revoked.row_version

    with pytest.raises(ReleaseError) as exc_save:
        service.save(make_manifest(tenant, version="2.0.0"))
    assert exc_save.value.code == ErrorCode.VERSION_CONFLICT
    assert "不可复用" in exc_save.value.message

    with pytest.raises(ReleaseError) as exc_rollback:
        service.rollback(tenant, "workflow", "verify-main", "2.0.0")
    assert exc_rollback.value.code == ErrorCode.REVOKED
    with pytest.raises(ReleaseError) as exc_resume:
        service.resume(v2.manifest_id)
    assert exc_resume.value.code == ErrorCode.REVOKED
    with pytest.raises(ReleaseError) as exc_optin:
        service.opt_in_agent(
            tenant, agent, "workflow", "verify-main", v2.manifest_id, now=VERIFY_NOW
        )
    assert exc_optin.value.code == ErrorCode.REVOKED
    with pytest.raises(ReleaseError) as exc_rollout:
        service.start_rollout(
            v2.manifest_id,
            agent,
            traffic_percent=50,
            observation_seconds=30,
            baseline_ref="eval:a16-v1",
            rollback_condition="regression>0",
            now=VERIFY_NOW,
        )
    assert exc_rollout.value.code == ErrorCode.REVOKED
    with pytest.raises(ReleaseError) as exc_rollback_agent:
        service.rollback_agent(tenant, agent, "workflow", "verify-main", "2.0.0")
    assert exc_rollback_agent.value.code == ErrorCode.REVOKED
    with pytest.raises(ReleaseError) as exc_active:
        service.resolve_active(tenant, "workflow", "verify-main")
    assert exc_active.value.code == ErrorCode.REVOKED

    legal = service.rollback(tenant, "workflow", "verify-main", "1.0.0", now=VERIFY_NOW)
    assert legal.manifest_id == v1.manifest_id
    assert service.get(v2.manifest_id).state == ReleaseState.REVOKED
    assert service.resolve_active(tenant, "workflow", "verify-main").manifest_id == (v1.manifest_id)


def test_tc018_neg_revoked_config_revision_cannot_be_resurrected() -> None:
    """TC-018-NEG：撤销的配置 revision 实时拒读，且不可恢复/回滚/复用。

    断言 resolve_config、resume_config_revision、rollback_config 与同 revision
    重登记的拒绝码，撤回后状态保持 REVOKED。
    """
    tenant = make_tenant()
    service = ReleaseService(clock=FrozenClock(VERIFY_NOW))
    schema = service.register_config_schema(tenant, make_schema())
    saved = service.save_config_revision(make_config_revision(tenant))
    validated = service.validate_config_revision(
        saved.revision_id, schema.schema_id, schema.version
    )
    approved = service.approve_config_revision(
        validated.revision_id, VERIFY_APPROVER, None, VERIFY_NOW
    )
    service.publish_config_revision(approved.revision_id, now=VERIFY_NOW)
    service.revoke_config_revision(saved.revision_id)

    with pytest.raises(ReleaseError) as exc_resolve:
        service.resolve_config(tenant, "verify-config")
    assert exc_resolve.value.code == ErrorCode.REVOKED
    with pytest.raises(ReleaseError) as exc_resume:
        service.resume_config_revision(saved.revision_id)
    assert exc_resume.value.code == ErrorCode.REVOKED
    with pytest.raises(ReleaseError) as exc_rollback:
        service.rollback_config(tenant, "verify-config", 1)
    assert exc_rollback.value.code == ErrorCode.REVOKED
    with pytest.raises(ReleaseError) as exc_save:
        service.save_config_revision(make_config_revision(tenant))
    assert exc_save.value.code == ErrorCode.VERSION_CONFLICT
    assert service.get_config_revision(saved.revision_id).state == ReleaseState.REVOKED


def test_tc018_neg_config_revision_unvalidated_expired_and_stale_fence() -> None:
    """TC-018-NEG：配置 revision 未验证/过期/陈旧 CAS 均拒绝且不切换绑定。

    独立断言未验证审批、未审批发布、过期发布、陈旧 expected_row_version
    与未注册 schema 的可诊断错误；正确 fence 才切换 config_binding。
    """
    tenant = make_tenant()
    service = ReleaseService(clock=FrozenClock(VERIFY_NOW))
    schema = service.register_config_schema(tenant, make_schema())
    draft = service.save_config_revision(
        make_config_revision(tenant, config_key="verify-config-draft")
    )
    with pytest.raises(ReleaseError) as exc_draft_approve:
        service.approve_config_revision(draft.revision_id, VERIFY_APPROVER, None, VERIFY_NOW)
    assert exc_draft_approve.value.code == ErrorCode.VERSION_CONFLICT
    with pytest.raises(ReleaseError) as exc_draft_publish:
        service.publish_config_revision(draft.revision_id, now=VERIFY_NOW)
    assert exc_draft_publish.value.code == ErrorCode.APPROVAL_REQUIRED

    r1 = service.save_config_revision(make_config_revision(tenant, revision=1))
    v1 = service.validate_config_revision(r1.revision_id, schema.schema_id, schema.version)
    a1 = service.approve_config_revision(v1.revision_id, VERIFY_APPROVER, None, VERIFY_NOW)
    b1 = service.publish_config_revision(a1.revision_id, now=VERIFY_NOW)
    assert b1.row_version == 1

    r2 = service.save_config_revision(make_config_revision(tenant, revision=2))
    v2 = service.validate_config_revision(r2.revision_id, schema.schema_id, schema.version)
    expired = service.approve_config_revision(
        v2.revision_id, VERIFY_APPROVER, VERIFY_NOW - timedelta(seconds=1), VERIFY_NOW
    )
    with pytest.raises(ReleaseError) as exc_expired:
        service.publish_config_revision(expired.revision_id, now=VERIFY_NOW)
    assert exc_expired.value.code == ErrorCode.APPROVAL_REQUIRED
    assert "过期" in exc_expired.value.message

    r3 = service.save_config_revision(make_config_revision(tenant, revision=3))
    v3 = service.validate_config_revision(r3.revision_id, schema.schema_id, schema.version)
    a3 = service.approve_config_revision(v3.revision_id, VERIFY_APPROVER, None, VERIFY_NOW)
    with pytest.raises(ReleaseError) as exc_stale:
        service.publish_config_revision(a3.revision_id, expected_row_version=0, now=VERIFY_NOW)
    assert exc_stale.value.code == ErrorCode.STALE_FENCE
    # 无公开配置绑定查询方法：用 resolve_config 证明绑定未被陈旧 fence 切换。
    assert service.resolve_config(tenant, "verify-config").revision_id == r1.revision_id
    newer = service.publish_config_revision(a3.revision_id, expected_row_version=1, now=VERIFY_NOW)
    assert newer.row_version == 2
    assert newer.revision_id == r3.revision_id

    with pytest.raises(ReleaseError) as exc_stale_rb:
        service.rollback_config(tenant, "verify-config", 1, expected_row_version=1)
    assert exc_stale_rb.value.code == ErrorCode.STALE_FENCE
    assert service.resolve_config(tenant, "verify-config").revision_id == r3.revision_id
    rolled = service.rollback_config(tenant, "verify-config", 1, expected_row_version=2)
    assert rolled.revision_id == r1.revision_id
    assert rolled.row_version == 3

    bad = service.save_config_revision(
        make_config_revision(tenant, revision=4, config_key="verify-config-bad")
    )
    with pytest.raises(ReleaseError) as exc_schema:
        service.validate_config_revision(bad.revision_id, "a16-unregistered-schema", "1")
    assert exc_schema.value.code == ErrorCode.MODEL_SCHEMA_INVALID
    assert service.get_config_revision(bad.revision_id).state == ReleaseState.DRAFT


def test_tc018_neg_inflight_pin_never_drifts_but_revocation_wins() -> None:
    """TC-018-NEG：在途固定跨共享升级/灰度扩量/重绑不漂移；撤销立即生效。

    独立断言首次 pin 幂等、旧运行保持 v1、新运行取 v2，以及 v1 撤销后旧运行
    REVOKED 而 v2 运行不受影响。
    """
    tenant = make_tenant()
    service = ReleaseService(clock=FrozenClock(VERIFY_NOW))
    agent = "verify-pin-agent"
    v1 = _published(service, tenant, version="1.0.0")
    service.opt_in_agent(tenant, agent, "workflow", "verify-main", v1.manifest_id, now=VERIFY_NOW)
    run_old = uuid4()
    run_canary = uuid4()
    run_new = uuid4()
    pinned_old = service.pin_for_run(
        tenant, run_old, agent, "workflow", "verify-main", now=VERIFY_NOW
    )
    assert pinned_old.manifest_id == v1.manifest_id

    v2 = _published(service, tenant, version="2.0.0")
    assert (
        service.resolve_for_agent(tenant, agent, "workflow", "verify-main").manifest_id
        == v1.manifest_id
    )
    assert (
        service.resolve_for_run(tenant, run_old, "workflow", "verify-main").manifest_id
        == v1.manifest_id
    )

    rollout = service.start_rollout(
        v2.manifest_id,
        agent,
        traffic_percent=100,
        observation_seconds=30,
        baseline_ref="eval:a16-v1",
        rollback_condition="regression>0.01",
        now=VERIFY_NOW,
    )
    assert (
        service.pin_for_run(
            tenant, run_canary, agent, "workflow", "verify-main", now=VERIFY_NOW
        ).manifest_id
        == v2.manifest_id
    )
    service.complete_rollout(
        rollout.rollout_id, expected_row_version=1, now=VERIFY_NOW + timedelta(seconds=31)
    )
    assert (
        service.resolve_for_agent(tenant, agent, "workflow", "verify-main").manifest_id
        == v2.manifest_id
    )
    assert (
        service.resolve_for_run(tenant, run_old, "workflow", "verify-main").manifest_id
        == v1.manifest_id
    )
    assert (
        service.resolve_for_run(tenant, run_canary, "workflow", "verify-main").manifest_id
        == v2.manifest_id
    )

    again = service.pin_for_run(
        tenant,
        run_old,
        agent,
        "workflow",
        "verify-main",
        traffic_key="different-traffic-key",
        now=VERIFY_NOW + timedelta(hours=2),
    )
    assert again.manifest_id == v1.manifest_id
    assert (
        service.pin_for_run(
            tenant, run_new, agent, "workflow", "verify-main", now=VERIFY_NOW
        ).manifest_id
        == v2.manifest_id
    )

    service.revoke(v1.manifest_id)
    with pytest.raises(ReleaseError) as exc_old:
        service.resolve_for_run(tenant, run_old, "workflow", "verify-main")
    assert exc_old.value.code == ErrorCode.REVOKED
    assert (
        service.resolve_for_run(tenant, run_new, "workflow", "verify-main").manifest_id
        == v2.manifest_id
    )
    assert (
        service.resolve_for_run(tenant, run_canary, "workflow", "verify-main").manifest_id
        == v2.manifest_id
    )


def test_tc018_neg_permission_probe_is_live_fail_closed_and_propagates_domain() -> None:
    """TC-018-NEG：实时权限活检在每次解析（含固定运行）执行，False/异常 fail-closed。

    DomainError 原样传播（保留 REVOKED 语义）；拒绝后清单仍为 PUBLISHED，
    证明拒绝来自活检而不是版本状态；恢复授权后再次可解析。
    """
    tenant = make_tenant()
    gate = {"allow": True, "mode": "bool", "calls": 0}

    def probe(tenant_id, resource_kind, resource_key, manifest) -> bool:
        """可切换的离线活检探针：统计调用次数并支持故障注入。"""
        gate["calls"] += 1
        if gate["mode"] == "boom":
            raise RuntimeError("probe transport down")
        if gate["mode"] == "domain":
            raise DomainError(ErrorCode.REVOKED, "policy revoked")
        return bool(gate["allow"])

    service = ReleaseService(authorization_probe=probe, clock=FrozenClock(VERIFY_NOW))
    agent = "verify-probe-agent"
    v1 = _published(service, tenant, version="1.0.0")
    service.opt_in_agent(tenant, agent, "workflow", "verify-main", v1.manifest_id, now=VERIFY_NOW)
    run_id = uuid4()
    assert (
        service.pin_for_run(
            tenant, run_id, agent, "workflow", "verify-main", now=VERIFY_NOW
        ).manifest_id
        == v1.manifest_id
    )

    calls_before = gate["calls"]
    assert (
        service.resolve_for_run(tenant, run_id, "workflow", "verify-main").manifest_id
        == v1.manifest_id
    )
    assert gate["calls"] == calls_before + 1

    gate["allow"] = False
    calls = (
        lambda: service.resolve_for_run(tenant, run_id, "workflow", "verify-main"),
        lambda: service.resolve_for_agent(tenant, agent, "workflow", "verify-main"),
        lambda: service.resolve_active(tenant, "workflow", "verify-main"),
        lambda: service.opt_in_agent(
            tenant, agent, "workflow", "verify-main", v1.manifest_id, now=VERIFY_NOW
        ),
        lambda: service.rollback(tenant, "workflow", "verify-main", "1.0.0", now=VERIFY_NOW),
    )
    for call in calls:
        with pytest.raises(ReleaseError) as exc:
            call()
        assert exc.value.code == ErrorCode.ACL_DENIED
        assert exc.value.retryable is False
    assert service.get(v1.manifest_id).state == ReleaseState.PUBLISHED

    gate["mode"] = "boom"
    with pytest.raises(ReleaseError) as exc_boom:
        service.resolve_for_run(tenant, run_id, "workflow", "verify-main")
    assert exc_boom.value.code == ErrorCode.ACL_DENIED
    gate["mode"] = "domain"
    with pytest.raises(DomainError) as exc_domain:
        service.resolve_for_agent(tenant, agent, "workflow", "verify-main")
    assert exc_domain.value.code == ErrorCode.REVOKED

    gate["mode"] = "bool"
    gate["allow"] = True
    assert (
        service.resolve_for_run(tenant, run_id, "workflow", "verify-main").manifest_id
        == v1.manifest_id
    )


def test_tc018_neg_rollout_requires_subscription_explicit_fields_and_observation() -> None:
    """TC-018-NEG：灰度必须显式订阅与完整参数；非法输入/未结束灰度均拒绝。

    独立断言非法流量/观察期/基准/回滚条件的可诊断错误、重复灰度、灰度中
    改绑/回滚拒绝、基准失败自动停止后不再分流且保持旧绑定。
    """
    tenant = make_tenant()
    service = ReleaseService(clock=FrozenClock(VERIFY_NOW))
    agent = "verify-rollout-agent"
    v1 = _published(service, tenant, version="1.0.0")
    service.opt_in_agent(tenant, agent, "workflow", "verify-main", v1.manifest_id, now=VERIFY_NOW)
    v2 = _published(service, tenant, version="2.0.0")

    invalid = (
        {
            "traffic_percent": 0,
            "observation_seconds": 30,
            "baseline_ref": "eval:a16",
            "rollback_condition": "regression>0",
        },
        {
            "traffic_percent": 101,
            "observation_seconds": 30,
            "baseline_ref": "eval:a16",
            "rollback_condition": "regression>0",
        },
        {
            "traffic_percent": True,
            "observation_seconds": 30,
            "baseline_ref": "eval:a16",
            "rollback_condition": "regression>0",
        },
        {
            "traffic_percent": 20,
            "observation_seconds": 0,
            "baseline_ref": "eval:a16",
            "rollback_condition": "regression>0",
        },
        {
            "traffic_percent": 20,
            "observation_seconds": False,
            "baseline_ref": "eval:a16",
            "rollback_condition": "regression>0",
        },
        {
            "traffic_percent": 20,
            "observation_seconds": 30,
            "baseline_ref": "   ",
            "rollback_condition": "regression>0",
        },
        {
            "traffic_percent": 20,
            "observation_seconds": 30,
            "baseline_ref": "eval:a16",
            "rollback_condition": "",
        },
    )
    for index, kwargs in enumerate(invalid):
        with pytest.raises(ReleaseError) as exc:
            service.start_rollout(v2.manifest_id, agent, now=VERIFY_NOW, **kwargs)
        assert exc.value.code == ErrorCode.MODEL_SCHEMA_INVALID, index

    with pytest.raises(ReleaseError) as exc_blank_agent:
        service.start_rollout(
            v2.manifest_id,
            "   ",
            traffic_percent=20,
            observation_seconds=30,
            baseline_ref="eval:a16",
            rollback_condition="regression>0",
            now=VERIFY_NOW,
        )
    assert exc_blank_agent.value.code == ErrorCode.MODEL_SCHEMA_INVALID

    with pytest.raises(ReleaseError) as exc_unsubscribed:
        service.start_rollout(
            v2.manifest_id,
            "verify-never-subscribed",
            traffic_percent=20,
            observation_seconds=30,
            baseline_ref="eval:a16",
            rollback_condition="regression>0",
            now=VERIFY_NOW,
        )
    assert exc_unsubscribed.value.code == ErrorCode.VERSION_CONFLICT
    with pytest.raises(ReleaseError) as exc_same:
        service.start_rollout(
            v1.manifest_id,
            agent,
            traffic_percent=20,
            observation_seconds=30,
            baseline_ref="eval:a16",
            rollback_condition="regression>0",
            now=VERIFY_NOW,
        )
    assert exc_same.value.code == ErrorCode.VERSION_CONFLICT

    rollout = service.start_rollout(
        v2.manifest_id,
        agent,
        traffic_percent=100,
        observation_seconds=120,
        baseline_ref="eval:a16-v1",
        rollback_condition="regression>0.01",
        now=VERIFY_NOW,
    )
    assert rollout.state == RolloutState.OBSERVING
    assert rollout.previous_manifest_id == v1.manifest_id
    assert rollout.previous_binding_row_version == 1
    with pytest.raises(ReleaseError) as exc_duplicate:
        service.start_rollout(
            v2.manifest_id,
            agent,
            traffic_percent=50,
            observation_seconds=30,
            baseline_ref="eval:a16-v1",
            rollback_condition="regression>0",
            now=VERIFY_NOW,
        )
    assert exc_duplicate.value.code == ErrorCode.VERSION_CONFLICT
    with pytest.raises(ReleaseError) as exc_optin_during:
        service.opt_in_agent(
            tenant, agent, "workflow", "verify-main", v2.manifest_id, now=VERIFY_NOW
        )
    assert exc_optin_during.value.code == ErrorCode.VERSION_CONFLICT
    with pytest.raises(ReleaseError) as exc_rollback_during:
        service.rollback_agent(tenant, agent, "workflow", "verify-main", "1.0.0")
    assert exc_rollback_during.value.code == ErrorCode.VERSION_CONFLICT

    with pytest.raises(ReleaseError) as exc_early:
        service.complete_rollout(
            rollout.rollout_id,
            expected_row_version=rollout.row_version,
            now=VERIFY_NOW + timedelta(seconds=119),
        )
    assert exc_early.value.code == ErrorCode.VERSION_CONFLICT
    assert "观察期" in exc_early.value.message
    with pytest.raises(ReleaseError) as exc_stale:
        service.complete_rollout(
            rollout.rollout_id,
            expected_row_version=99,
            now=VERIFY_NOW + timedelta(seconds=121),
        )
    assert exc_stale.value.code == ErrorCode.STALE_FENCE
    kept = service.get_agent_binding(tenant, agent, "workflow", "verify-main")
    assert kept is not None
    assert kept.manifest_id == v1.manifest_id
    assert kept.row_version == 1
    done = service.complete_rollout(
        rollout.rollout_id,
        expected_row_version=1,
        now=VERIFY_NOW + timedelta(seconds=121),
    )
    assert done.manifest_id == v2.manifest_id
    assert done.row_version == 2

    v3 = _published(service, tenant, version="3.0.0")
    rollout3 = service.start_rollout(
        v3.manifest_id,
        agent,
        traffic_percent=100,
        observation_seconds=30,
        baseline_ref="eval:a16-v2",
        rollback_condition="regression>0.01",
        now=VERIFY_NOW,
    )
    stopped = service.report_baseline_result(rollout3.rollout_id, False)
    assert stopped.state == RolloutState.AUTO_STOPPED
    assert stopped.rollback_blocked_reason is None
    resolved = service.resolve_for_agent(
        tenant, agent, "workflow", "verify-main", traffic_key="x", now=VERIFY_NOW
    )
    assert resolved.manifest_id == v2.manifest_id
    with pytest.raises(ReleaseError) as exc_stopped_complete:
        service.complete_rollout(rollout3.rollout_id, now=VERIFY_NOW + timedelta(seconds=31))
    assert exc_stopped_complete.value.code == ErrorCode.VERSION_CONFLICT
