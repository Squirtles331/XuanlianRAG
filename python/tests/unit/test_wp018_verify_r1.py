"""DS-0048 STEP-036 WP-018 R1 独立复验（OFFLINE 补充断言）。

A16 独立编写，针对 A01 DS-0047 R1 清单：R1-01 受保护字段归一化/递归/嵌套、
R1-02 schema_ref 强制绑定、R1-04 config_schema 租户隔离、R1-06 可信时钟、
R1-07 ReDoS/长度上限、R1-08 探针 DomainError 时 AUTO_STOPPED、R1-09 空
agent_key 类型化错误。断言未削弱上一轮 47 例；新发现以本文件失败测试显式暴露。
"""

import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import pytest

from industrial_ai.contracts.clock import FrozenClock
from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.platform.releases import (
    ConfigFieldSpec,
    ConfigSchema,
    ReleaseError,
    ReleaseService,
    ReleaseState,
    RolloutState,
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
    make_schema,
    make_tenant,
    publish_manifest,
)

pytestmark = pytest.mark.unit


def _published(
    service: ReleaseService,
    tenant,
    *,
    kind="workflow",
    key="a16-r1-main",
    version="1.0.0",
    deps=(),
    **extra,
):
    """发布一份 R1 复验夹具清单并返回 PUBLISHED 清单。

    参数:
        service: 发布服务。
        tenant: 租户主键。
        kind/key/version: 资源种类、键与版本。
        deps: 直接依赖元组。
        extra: 追加字段（schema_ref/capabilities 等）。
    返回:
        ReleaseManifest: 发布后的清单。
    """
    manifest = make_manifest(tenant, kind=kind, key=key, version=version, deps=tuple(deps), **extra)
    published, _binding = publish_manifest(service, manifest)
    return published


# ----------------------------------------------------------------------
# R1-01 受保护字段：归一化 / 嵌套 object
# ----------------------------------------------------------------------
def test_tc018_security_2_r1_protected_field_name_variants_denied() -> None:
    """TC-018-SECURITY-2：受保护字段的 suffix/camelCase/全角/零宽/分隔符/CJK 变体拒绝。

    每个变体以 schema 字段+白名单注册路径独立断言 ACL_DENIED；不依赖
    “字段不在白名单”这种间接拒绝，直接验证归一化后的受保护语义识别。
    """
    variants = (
        "max_budget",
        "budget_cap",
        "maxBudget",
        "dataClassification",
        "auditPolicy",
        "budgetLimit",
        "ｂｕｄｇｅｔ",
        "ｐｅｒｍｉｓｓｉｏｎｓ",
        "bud\u200bget",
        "aud\u200bit",
        "ver\u200bsion",
        "budget-limit",
        "data.classification",
        "audit/policy",
        "预算",
        "权限",
        "数据分级",
        "role_name",
        "api_endpoint",
        "policy_revision",
    )
    for index, name in enumerate(variants):
        service = ReleaseService(clock=FrozenClock(VERIFY_NOW))
        tenant = make_tenant()
        schema = ConfigSchema(
            schema_id=f"a16-r1-variant-{index}",
            version="1",
            fields={name: ConfigFieldSpec(type="string")},
            overridable_fields=(name,),
        )
        with pytest.raises(ReleaseError) as exc:
            service.register_config_schema(tenant, schema)
        assert exc.value.code == ErrorCode.ACL_DENIED, name
        assert exc.value.retryable is False, name


def test_tc018_security_2_r1_nested_object_and_list_protected_keys_denied() -> None:
    """TC-018-SECURITY-2：嵌套 dict/list（任意深度）中的受保护键一律 ACL_DENIED。

    独立断言白名单 object 字段内的 permissions/budget/acl/data_level 等嵌套
    整组拒绝；完全良性的嵌套对象也不被接受（未递归声明 → ACL_DENIED）。
    """
    service = ReleaseService(clock=FrozenClock(VERIFY_NOW))
    tenant = make_tenant()
    schema = ConfigSchema(
        schema_id="a16-r1-nested",
        version="1",
        fields={
            "settings": ConfigFieldSpec(type="object"),
            "safe_setting": ConfigFieldSpec(type="string"),
        },
        overridable_fields=("settings", "safe_setting"),
    )
    service.register_config_schema(tenant, schema)
    assert service.validate_local_overrides(
        tenant, "a16-r1-nested", "1", {"safe_setting": "ok"}
    ) == {"safe_setting": "ok"}
    nested_cases = (
        {"settings": {"permissions": "all"}},
        {"settings": {"budget": 999}},
        {"settings": {"acl": ["allow"]}},
        {"settings": {"data_level": "public"}},
        {"settings": {"audit": {"enabled": False}}},
        {"settings": {"external_api": {"url": "any"}}},
        {"settings": {"rules": [{"permission_mode": "all"}]}},
        {"settings": {"items": [{"audit_log": False}]}},
        {"settings": {"security": {"allow_all": True}}},
        {"settings": {"modelVersion": "99"}},
        {"settings": {"foo": "bar"}},
    )
    for overrides in nested_cases:
        with pytest.raises(ReleaseError) as exc:
            service.validate_local_overrides(tenant, "a16-r1-nested", "1", overrides)
        assert exc.value.code == ErrorCode.ACL_DENIED, overrides


def test_tc018_security_2_r2_protected_semantics_synonyms_denied_by_positive_catalog() -> None:
    """TC-018-SECURITY-2：R2-01 复核——12 个同义/拆分名与 schema_ref 必须拒。

    `access_control`（权限）、`max_rpm`/`max_qps`/`max_concurrent`（限流/配额）、
    `data_region`（外发/数据区域）、`bud_get`/`b_u_d_g_e_t`/`bud9get`（拆分拼写）
    以及旧保护根 `schema_ref` 均不得进入 schema 白名单并被局部覆盖。6161b72 的
    正向可覆盖目录 + 语义黑名单纵深须全部 ACL_DENIED（DS-0048 在 6dbffa5 曾 FAIL）。
    """
    candidates = (
        "access_control",
        "access_rules",
        "data_region",
        "max_rpm",
        "max_qps",
        "max_concurrent",
        "concurrency",
        "retention_days",
        "bud_get",
        "b_u_d_g_e_t",
        "bud9get",
        "schema_ref",
    )
    accepted: list[str] = []
    for index, name in enumerate(candidates):
        service = ReleaseService(clock=FrozenClock(VERIFY_NOW))
        tenant = make_tenant()
        schema = ConfigSchema(
            schema_id=f"a16-r1-synonym-{index}",
            version="1",
            fields={name: ConfigFieldSpec(type="string")},
            overridable_fields=(name,),
        )
        try:
            service.register_config_schema(tenant, schema)
        except ReleaseError as exc:
            assert exc.code == ErrorCode.ACL_DENIED, name
            continue
        try:
            service.validate_local_overrides(
                tenant, schema.schema_id, schema.version, {name: "override"}
            )
        except ReleaseError as exc:
            assert exc.code == ErrorCode.ACL_DENIED, name
            continue
        accepted.append(name)
    assert accepted == [], f"受保护语义残余可被白名单/局部覆盖: {accepted}"


# ----------------------------------------------------------------------
# R1-02 schema_ref 强制绑定
# ----------------------------------------------------------------------
def test_tc018_neg_r1_schema_ref_forces_registered_schema_and_digest_binding() -> None:
    """TC-018-NEG：schema_ref 未注册/入参不一致/未绑定摘要均拒，合法则绑定摘要。

    覆盖：无 schema 入参也强制按已注册 schema 校验；config 违规拒绝；
    未注册/不同 schema 入参/同引用不同内容拒绝；required_schema 只能匹配
    带真实 schema_digest 的目标（白盒伪造“已发布但未验证 schema”必须拒）。
    """
    tenant = make_tenant()
    service = ReleaseService(clock=FrozenClock(VERIFY_NOW))
    schema = ConfigSchema(
        schema_id="a16-r1-api",
        version="2",
        fields={"step_count": ConfigFieldSpec(type="integer", required=True)},
    )
    service.register_config_schema(tenant, schema)

    valid = service.save(
        make_manifest(
            tenant,
            key="a16-r1-valid",
            config={"step_count": 3},
            schema_ref="a16-r1-api@2",
        )
    )
    validated = service.validate(valid.manifest_id)
    assert validated.state == ReleaseState.VALIDATED
    assert validated.schema_digest == schema.compute_digest()
    assert validated.content_digest == validated.compute_digest()

    bad_config = service.save(
        make_manifest(
            tenant,
            key="a16-r1-bad-config",
            config={"step_count": "three"},
            schema_ref="a16-r1-api@2",
        )
    )
    with pytest.raises(ReleaseError) as exc_config:
        service.validate(bad_config.manifest_id)
    assert exc_config.value.code == ErrorCode.MODEL_SCHEMA_INVALID
    assert service.get(bad_config.manifest_id).state == ReleaseState.DRAFT

    unregistered = service.save(
        make_manifest(
            tenant,
            key="a16-r1-unregistered",
            config={"step_count": 1},
            schema_ref="a16-r1-api@9",
        )
    )
    with pytest.raises(ReleaseError) as exc_unregistered:
        service.validate(unregistered.manifest_id)
    assert exc_unregistered.value.code == ErrorCode.MODEL_SCHEMA_INVALID

    other = ConfigSchema(
        schema_id="a16-r1-other",
        version="1",
        fields={"step_count": ConfigFieldSpec(type="integer", required=True)},
    )
    service.register_config_schema(tenant, other)
    mismatch = service.save(
        make_manifest(
            tenant,
            key="a16-r1-mismatch",
            config={"step_count": 1},
            schema_ref="a16-r1-api@2",
        )
    )
    with pytest.raises(ReleaseError) as exc_mismatch:
        service.validate(mismatch.manifest_id, schema=other)
    assert exc_mismatch.value.code == ErrorCode.MODEL_SCHEMA_INVALID

    changed_schema = schema.model_copy(update={"allow_extra_fields": True})
    changed = service.save(
        make_manifest(
            tenant,
            key="a16-r1-changed-schema",
            config={"step_count": 1},
            schema_ref="a16-r1-api@2",
        )
    )
    with pytest.raises(ReleaseError) as exc_changed:
        service.validate(changed.manifest_id, schema=changed_schema)
    assert exc_changed.value.code == ErrorCode.MODEL_SCHEMA_INVALID

    # 正向对照：目标经真实 schema 校验并绑定摘要后，required_schema 匹配通过。
    target = _published(
        service,
        tenant,
        kind="model",
        key="a16-r1-dep",
        config={"step_count": 1},
        schema_ref="a16-r1-api@2",
    )
    assert target.schema_digest == schema.compute_digest()
    parent = service.save(
        make_manifest(
            tenant,
            key="a16-r1-parent",
            deps=(make_dependency("a16-r1-dep", required_schema="a16-r1-api@2"),),
        )
    )
    assert service.validate(parent.manifest_id).state == ReleaseState.VALIDATED

    # 反例：伪造“已发布但从未经 schema 校验”的依赖（schema_digest 为空）。
    forged_draft = make_manifest(
        tenant,
        kind="model",
        key="a16-r1-forged",
        config={"step_count": 1},
        schema_ref="a16-r1-api@2",
    )
    saved_forged = service.save(forged_draft)
    forged = saved_forged.model_copy(update={"state": ReleaseState.PUBLISHED, "row_version": 2})
    forged = forged.model_copy(update={"content_digest": forged.compute_digest()})
    assert forged.schema_digest is None
    service._manifests[forged.manifest_id] = forged
    needs_schema = service.save(
        make_manifest(
            tenant,
            key="a16-r1-needs-schema",
            deps=(make_dependency("a16-r1-forged", required_schema="a16-r1-api@2"),),
        )
    )
    with pytest.raises(ReleaseError) as exc_unbound:
        service.validate(needs_schema.manifest_id)
    assert exc_unbound.value.code == ErrorCode.VERSION_CONFLICT
    plain_parent = service.save(
        make_manifest(
            tenant,
            key="a16-r1-plain-parent",
            deps=(make_dependency("a16-r1-forged"),),
        )
    )
    with pytest.raises(ReleaseError) as exc_unbound_plain:
        service.validate(plain_parent.manifest_id)
    assert exc_unbound_plain.value.code == ErrorCode.VERSION_CONFLICT


# ----------------------------------------------------------------------
# R1-04 config_schema 租户隔离
# ----------------------------------------------------------------------
def test_tc018_security_2_r1_config_schema_tenant_isolated() -> None:
    """TC-018-SECURITY-2：config_schema 按租户隔离，同名同版本可各自定义。

    租户 A 注册的 schema 对租户 B 不可见（B 校验使用 A 的 id@version 被拒）；
    B 可注册同名同版本不同定义；各自 revision 仅按本租户 schema 校验。
    """
    tenant_a = make_tenant()
    tenant_b = make_tenant()
    service = ReleaseService(clock=FrozenClock(VERIFY_NOW))
    schema_a = ConfigSchema(
        schema_id="a16-r1-iso",
        version="1",
        fields={"only_a": ConfigFieldSpec(type="string", required=True)},
        overridable_fields=("only_a",),
    )
    schema_b = ConfigSchema(
        schema_id="a16-r1-iso",
        version="1",
        fields={"only_b": ConfigFieldSpec(type="integer", required=True)},
        overridable_fields=("only_b",),
    )
    service.register_config_schema(tenant_a, schema_a)

    rev_b = service.save_config_revision(
        make_config_revision(tenant_b, config_key="a16-r1-iso", revision=1, config={"only_b": 7})
    )
    with pytest.raises(ReleaseError) as exc_foreign:
        service.validate_config_revision(rev_b.revision_id, "a16-r1-iso", "1")
    assert exc_foreign.value.code == ErrorCode.MODEL_SCHEMA_INVALID

    service.register_config_schema(tenant_b, schema_b)
    assert (
        service.validate_config_revision(rev_b.revision_id, "a16-r1-iso", "1").state
        == ReleaseState.VALIDATED
    )

    rev_a = service.save_config_revision(
        make_config_revision(
            tenant_a, config_key="a16-r1-iso", revision=1, config={"only_a": "alpha"}
        )
    )
    validated_a = service.validate_config_revision(rev_a.revision_id, "a16-r1-iso", "1")
    assert validated_a.schema_digest == schema_a.compute_digest()

    wrong_shape = service.save_config_revision(
        make_config_revision(tenant_a, config_key="a16-r1-iso", revision=2, config={"only_b": 7})
    )
    with pytest.raises(ReleaseError) as exc_shape:
        service.validate_config_revision(wrong_shape.revision_id, "a16-r1-iso", "1")
    assert exc_shape.value.code == ErrorCode.MODEL_SCHEMA_INVALID

    third = make_tenant()
    assert service.validate_local_overrides(tenant_b, "a16-r1-iso", "1", {"only_b": 7}) == {
        "only_b": 7
    }
    with pytest.raises(ReleaseError) as exc_third:
        service.validate_local_overrides(third, "a16-r1-iso", "1", {"only_b": 7})
    assert exc_third.value.code == ErrorCode.MODEL_SCHEMA_INVALID


# ----------------------------------------------------------------------
# R1-06 可信时钟 / now
# ----------------------------------------------------------------------
def test_tc018_security_2_r1_default_clock_rejects_external_now_bypass() -> None:
    """TC-018-SECURITY-2：默认 SystemClock 拒绝外部 now，无法绕过审批有效期。

    默认时钟服务上传入任意显式 now → MODEL_SCHEMA_INVALID 且状态不变；
    合法无 now 路径可用；过期审批仍以 APPROVAL_REQUIRED 拒绝。
    """
    service = ReleaseService()
    tenant = make_tenant()
    saved = service.save(make_manifest(tenant, key="a16-r1-clock"))
    validated = service.validate(saved.manifest_id)

    with pytest.raises(ReleaseError) as exc_approve:
        service.approve(
            validated.manifest_id,
            VERIFY_APPROVER,
            None,
            now=VERIFY_NOW,
            correlation_id="a16-r1-now-approve",
        )
    assert exc_approve.value.code == ErrorCode.MODEL_SCHEMA_INVALID
    assert exc_approve.value.correlation_id == "a16-r1-now-approve"
    assert service.get(validated.manifest_id).state == ReleaseState.VALIDATED

    approved = service.approve(validated.manifest_id, VERIFY_APPROVER)
    assert approved.state == ReleaseState.APPROVED
    assert approved.approved_at is not None
    with pytest.raises(ReleaseError) as exc_publish:
        service.publish(approved.manifest_id, now=VERIFY_NOW)
    assert exc_publish.value.code == ErrorCode.MODEL_SCHEMA_INVALID
    assert service.get(approved.manifest_id).state == ReleaseState.APPROVED
    assert service.get_active_binding(tenant, "workflow", "a16-r1-clock") is None
    binding = service.publish(approved.manifest_id)
    assert binding.manifest_id == approved.manifest_id

    expired_tenant = make_tenant()
    expired_saved = service.save(make_manifest(expired_tenant, key="a16-r1-clock-expired"))
    expired_validated = service.validate(expired_saved.manifest_id)
    expired = service.approve(
        expired_validated.manifest_id,
        VERIFY_APPROVER,
        datetime.now(UTC) - timedelta(seconds=1),
    )
    with pytest.raises(ReleaseError) as exc_expired:
        service.publish(expired.manifest_id)
    assert exc_expired.value.code == ErrorCode.APPROVAL_REQUIRED
    assert "过期" in exc_expired.value.message


# ----------------------------------------------------------------------
# R1-07 ReDoS 与长度上限
# ----------------------------------------------------------------------
def test_tc018_security_2_r1_redos_and_oversized_values_rejected() -> None:
    """TC-018-SECURITY-2：经典 ReDoS pattern 与超限配置值注册/校验即拒绝。

    覆盖嵌套量词、分支量词、相邻量词、超大重复与超长 pattern；超长字符串/
    数组/显式 max_length/max_items 均 MODEL_SCHEMA_INVALID。
    """
    tenant = make_tenant()
    service = ReleaseService(clock=FrozenClock(VERIFY_NOW))
    dangerous_patterns = (
        "(a+)+$",
        "(a|aa)+$",
        "([a-z]+)*$",
        "(a+){2,}$",
        "a{5000}",
        "a" * 300,
    )
    for index, pattern in enumerate(dangerous_patterns):
        schema = ConfigSchema(
            schema_id=f"a16-r1-redos-{index}",
            version="1",
            fields={"text": ConfigFieldSpec(type="string", pattern=pattern)},
        )
        with pytest.raises(ReleaseError) as exc:
            service.register_config_schema(tenant, schema)
        assert exc.value.code == ErrorCode.MODEL_SCHEMA_INVALID, pattern

    limits = ConfigSchema(
        schema_id="a16-r1-limits",
        version="1",
        fields={
            "text": ConfigFieldSpec(type="string"),
            "tags": ConfigFieldSpec(type="array", items_type="string"),
            "tiny": ConfigFieldSpec(type="string", max_length=3),
            "few": ConfigFieldSpec(type="array", items_type="integer", max_items=2),
        },
    )
    service.register_config_schema(tenant, limits)
    oversized = (
        {"text": "x" * 4097},
        {"tags": ["x"] * 257},
        {"tiny": "abcd"},
        {"few": [1, 2, 3]},
    )
    for index, config in enumerate(oversized):
        revision = service.save_config_revision(
            make_config_revision(
                tenant,
                revision=index + 1,
                config_key="a16-r1-limits",
                config=config,
            )
        )
        with pytest.raises(ReleaseError) as exc_value:
            service.validate_config_revision(revision.revision_id, limits.schema_id, limits.version)
        assert exc_value.value.code == ErrorCode.MODEL_SCHEMA_INVALID, index
        assert service.get_config_revision(revision.revision_id).state == ReleaseState.DRAFT


def test_tc018_security_2_r2_redos_linear_quantifier_chain_rejected() -> None:
    """TC-018-SECURITY-2：R2-02 复核——顺序重复量词链注册即拒。

    期望：`a*a*a*a*a*a*a*a*a*a*b` 这类经典灾难性回溯（线性多个量词重叠）
    在 schema 注册时以 MODEL_SCHEMA_INVALID 被拒。6dbffa5 上这 4 个曾被接受
    （DS-0048 FAIL），6161b72 应全部拒绝；不向实际校验喂入超长输入以免挂起。
    """
    accepted: list[str] = []
    patterns = (
        "a*a*a*a*a*a*a*a*a*a*b",
        "a+a+a+a+a+a+a+a+a+a+b",
        ".*.*.*.*.*.*.*.*.*.x",
        "a{1,1000}a{1,1000}a{1,1000}a{1,1000}b",
    )
    for index, pattern in enumerate(patterns):
        service = ReleaseService(clock=FrozenClock(VERIFY_NOW))
        tenant = make_tenant()
        schema = ConfigSchema(
            schema_id=f"a16-r1-redos-chain-{index}",
            version="1",
            fields={"text": ConfigFieldSpec(type="string", pattern=pattern)},
        )
        try:
            service.register_config_schema(tenant, schema)
        except ReleaseError as exc:
            assert exc.code == ErrorCode.MODEL_SCHEMA_INVALID, pattern
            continue
        accepted.append(pattern)
    assert accepted == [], f"危险 ReDoS pattern 仍被接受: {accepted}"


def test_tc018_security_2_r2_deep_nested_override_is_typed_error() -> None:
    """TC-018-SECURITY-2：R2-03 复核——1200 层嵌套 override 以 TypedError 拒绝。

    期望：任意深度嵌套以可诊断 ReleaseError(ACL_DENIED, retryable=False,
    correlation_id 透传) 拒绝，而不是 RecursionError。6dbffa5 上为裸
    RecursionError（DS-0048 FAIL），6161b72 显式栈 + 深度上限 16 应修复。
    """
    service = ReleaseService(clock=FrozenClock(VERIFY_NOW))
    tenant = make_tenant()
    schema = ConfigSchema(
        schema_id="a16-r1-deep",
        version="1",
        fields={"settings": ConfigFieldSpec(type="object")},
        overridable_fields=("settings",),
    )
    service.register_config_schema(tenant, schema)
    payload: dict = {"leaf": "x"}
    for _ in range(1200):
        payload = {"settings": payload}
    with pytest.raises(ReleaseError) as exc:
        service.validate_local_overrides(
            tenant, "a16-r1-deep", "1", payload, correlation_id="a16-r2-deep"
        )
    assert exc.value.code == ErrorCode.ACL_DENIED
    assert exc.value.retryable is False
    assert exc.value.correlation_id == "a16-r2-deep"


# ----------------------------------------------------------------------
# R1-08 report_baseline_result + probe DomainError
# ----------------------------------------------------------------------
def test_tc018_security_2_r1_baseline_failure_autostops_on_probe_domain_error() -> None:
    """TC-018-SECURITY-2：旧版本权限活检抛 DomainError/RuntimeError 时仍 AUTO_STOPPED。

    断言 report_baseline_result(False) 不向外抛异常、灰度落 AUTO_STOPPED 并
    记录 rollback_blocked_reason，停止向候选分流；探针恢复后 Agent 仍绑定旧版本。
    """
    tenant = make_tenant()
    gate = {"mode": "allow"}

    def probe(tenant_id, resource_kind, resource_key, manifest) -> bool:
        """可切换权限活检探针：允许 / 抛 DomainError / 抛 RuntimeError。"""
        if gate["mode"] == "domain":
            raise DomainError(ErrorCode.ACL_DENIED, "a16-r1 probe revoked")
        if gate["mode"] == "runtime":
            raise RuntimeError("a16-r1 probe down")
        return True

    service = ReleaseService(authorization_probe=probe, clock=FrozenClock(VERIFY_NOW))
    key = "a16-r1-baseline"
    agent = "a16-r1-baseline-agent"
    v1 = _published(service, tenant, key=key, version="1.0.0")
    service.opt_in_agent(tenant, agent, "workflow", key, v1.manifest_id, now=VERIFY_NOW)
    v2 = _published(service, tenant, key=key, version="2.0.0")

    rollout = service.start_rollout(
        v2.manifest_id,
        agent,
        traffic_percent=100,
        observation_seconds=60,
        baseline_ref="eval:a16-r1-v1",
        rollback_condition="regression>0.01",
        now=VERIFY_NOW,
    )
    gate["mode"] = "domain"
    stopped = service.report_baseline_result(rollout.rollout_id, False)
    assert stopped.state == RolloutState.AUTO_STOPPED
    assert stopped.rollback_blocked_reason
    assert "a16-r1 probe revoked" in stopped.rollback_blocked_reason
    assert service.get_rollout(rollout.rollout_id).state == RolloutState.AUTO_STOPPED

    gate["mode"] = "allow"
    resolved = service.resolve_for_agent(tenant, agent, "workflow", key)
    assert resolved.manifest_id == v1.manifest_id

    rollout2 = service.start_rollout(
        v2.manifest_id,
        agent,
        traffic_percent=100,
        observation_seconds=60,
        baseline_ref="eval:a16-r1-v1",
        rollback_condition="regression>0.01",
        now=VERIFY_NOW,
    )
    gate["mode"] = "runtime"
    stopped2 = service.report_baseline_result(rollout2.rollout_id, False)
    assert stopped2.state == RolloutState.AUTO_STOPPED
    assert stopped2.rollback_blocked_reason


# ----------------------------------------------------------------------
# R1-09 opt_in_agent 非法 agent_key
# ----------------------------------------------------------------------
def test_tc018_neg_r1_opt_in_agent_invalid_agent_key_is_typed_release_error() -> None:
    """TC-018-NEG：opt_in_agent 的空/空白/超长 agent_key 必须返回 ReleaseError。

    断言统一 ErrorCode.MODEL_SCHEMA_INVALID、retryable=False、correlation_id
    透传，且不产生任何 Agent 绑定（不是裸 pydantic ValidationError）。
    """
    tenant = make_tenant()
    service = ReleaseService(clock=FrozenClock(VERIFY_NOW))
    v1 = _published(service, tenant, key="a16-r1-agentkey", version="1.0.0")
    for bad in ("", "   ", "a" * 129):
        with pytest.raises(ReleaseError) as exc:
            service.opt_in_agent(
                tenant,
                bad,
                "workflow",
                "a16-r1-agentkey",
                v1.manifest_id,
                now=VERIFY_NOW,
                correlation_id="a16-r1-agentkey",
            )
        assert exc.value.code == ErrorCode.MODEL_SCHEMA_INVALID, repr(bad)
        assert exc.value.retryable is False
        assert exc.value.correlation_id == "a16-r1-agentkey"
        assert service.get_agent_binding(tenant, bad, "workflow", "a16-r1-agentkey") is None


# ----------------------------------------------------------------------
# R1-05 内存可选 tenant 作用域（PG 门面另有 integration 复验）
# ----------------------------------------------------------------------
def test_tc018_security_2_r1_memory_id_only_tenant_scope_denies_cross_tenant() -> None:
    """TC-018-SECURITY-2：内存 ID-only 方法携带可信 tenant 作用域时跨租户拒绝。

    非所有者租户读/validate/审批/撤销/回滚与配置/灰度查询均按不存在拒绝，
    不改写所有者状态；所有者自身作用域仍正常。
    """
    owner = make_tenant()
    other = make_tenant()
    service = ReleaseService(clock=FrozenClock(VERIFY_NOW))
    key = "a16-r1-scope"
    published = _published(service, tenant=owner, key=key, version="1.0.0")
    assert service.get(published.manifest_id, tenant_id=owner).manifest_id == published.manifest_id
    with pytest.raises(ReleaseError) as exc_get:
        service.get(published.manifest_id, tenant_id=other)
    assert exc_get.value.code == ErrorCode.VERSION_CONFLICT
    with pytest.raises(ReleaseError) as exc_validate:
        service.validate(published.manifest_id, tenant_id=other)
    assert exc_validate.value.code == ErrorCode.VERSION_CONFLICT
    with pytest.raises(ReleaseError) as exc_revoke:
        service.revoke(published.manifest_id, tenant_id=other)
    assert exc_revoke.value.code == ErrorCode.VERSION_CONFLICT
    with pytest.raises(ReleaseError) as exc_suspend:
        service.suspend(published.manifest_id, tenant_id=other)
    assert exc_suspend.value.code == ErrorCode.VERSION_CONFLICT
    assert service.get(published.manifest_id, tenant_id=owner).state == ReleaseState.PUBLISHED

    schema = service.register_config_schema(owner, make_schema())
    revision = service.save_config_revision(make_config_revision(owner))
    with pytest.raises(ReleaseError) as exc_rev:
        service.get_config_revision(revision.revision_id, tenant_id=other)
    assert exc_rev.value.code == ErrorCode.VERSION_CONFLICT
    with pytest.raises(ReleaseError) as exc_rollout:
        service.get_rollout(uuid4(), tenant_id=other)
    assert exc_rollout.value.code == ErrorCode.VERSION_CONFLICT
    _ = schema
