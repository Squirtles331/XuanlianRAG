"""工业固定和混合图的离线准入测试。

测试目录中的假执行器在被实际调用时立即失败，不能作为生产启用依据。
"""

from typing import Literal, cast
from uuid import UUID, uuid4

import pytest
from sqlalchemy import Connection
from tests.unit.test_wp026_compiler import enabled

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.runtime.workflow_definition.catalog import NodeCatalog
from industrial_ai.runtime.workflow_definition.compiler import Compiler, Permission
from industrial_ai.runtime.workflow_definition.contracts import Node, digest
from industrial_ai.runtime.workflow_engine.decisions import control_nodes
from industrial_ai.runtime.workflow_engine.delivery import (
    Delivery,
    DeliveryTemplate,
    Handover,
    ServiceRef,
    deliver,
    prepare_delivery,
    readiness,
    template,
)

pytestmark = pytest.mark.unit


def resource() -> ServiceRef:
    """生成唯一合成资源。

    不引用任何真实预算或账号。
    """
    return ServiceRef(release_id=uuid4(), budget_id=uuid4())


def define(mode: Literal["fixed", "hybrid"]) -> DeliveryTemplate:
    """构造两个分析分支与独立写作资源。

    混合模式额外提供计划版本。
    """
    return DeliveryTemplate(
        mode=mode,
        semantic_version="1.0.0",
        format="docx",
        specialists=(resource(), resource()),
        writer=resource(),
        policy_id=uuid4(),
        review=resource(),
        collaboration=resource() if mode == "hybrid" else None,
    )


def grant(node: Node) -> Permission:
    """根据合成的静态资源合同提供编译权限。

    编译通过不调用外部执行器。
    """
    args = {"node_digest": digest(node.model_dump(mode="json")), "approval_digest": "a" * 64}
    if node.type_key == "agent":
        inputs = {"goal": "string"}
        outputs = {"report": "object"}
        if node.node_id == "author":
            inputs["reports"] = "array"
            if "team" in node.input_bindings:
                inputs["team"] = "object"
            outputs = {"material": "string", "facts": "array"}
        return Permission.model_validate(
            {**args, "child_paths": ((uuid4(),),), "inputs": inputs, "outputs": outputs}
        )
    return Permission.model_validate(
        {
            **args,
            "child_paths": ((uuid4(),),) if node.type_key == "collaboration" else (),
            "formal_gate": node.type_key == "artifact",
        }
    )


@pytest.mark.parametrize("mode", ["fixed", "hybrid"])
def test_template(mode: Literal["fixed", "hybrid"]) -> None:
    """在合同层检查并发分析、写作、审核、签核和成果的完整顺序。

    生产注册目录未全部就绪时禁止生成正式编排。
    """
    spec = define(mode)
    catalog = NodeCatalog(control_nodes())
    checks = readiness(catalog, lambda s: s.key != "merge")
    assert not checks.complete and "N14" in checks.disconnected and "N04" in checks.disabled
    with pytest.raises(DomainError) as err:
        prepare_delivery(uuid4(), spec, Compiler(catalog), lambda _: True)
    assert err.value.code == ErrorCode.NODE_DISABLED
    compiler = Compiler(enabled(), resolve=lambda _, n: grant(n))
    ir = prepare_delivery(uuid4(), spec, compiler, lambda _: True)
    assert ("team" in ir.order) == (mode == "hybrid")
    assert ir.dependencies["joined"] == ("specialist0", "specialist1")
    assert ir.order[-5:] == ("author", "review", "sign", "deliver", "done")
    with pytest.raises(DomainError):
        template(spec.model_copy(update={"mode": "fixed" if mode == "hybrid" else "hybrid"}))


def test_gate_precedes_publication() -> None:
    """确保审批回执绑定当前出件步骤，过期、错误或替换后不能交付。

    对账回执不能来自其他文档。
    """
    ir = prepare_delivery(
        uuid4(), define("fixed"), Compiler(enabled(), resolve=lambda _, n: grant(n)), lambda _: True
    )
    cmd = Delivery(
        tenant_id=uuid4(),
        project_id=uuid4(),
        run_id=uuid4(),
        step_id=uuid4(),
        node_id="deliver",
        ir_digest=ir.fingerprint(),
        material_id=uuid4(),
        material_digest="1" * 64,
        proof_id=uuid4(),
        proof_digest="2" * 64,
        report_id=uuid4(),
        format="docx",
    )
    conn = cast(Connection, object())
    with pytest.raises(DomainError) as err:
        deliver(
            conn,
            cmd,
            authorize=lambda *_: ir,
            require=lambda *_: "",
            register=lambda *_: pytest.fail("不得发布"),
        )
    assert err.value.code == ErrorCode.REVIEW_BLOCKED
    with pytest.raises(DomainError):
        deliver(
            conn,
            cmd.model_copy(update={"node_id": "author"}),
            authorize=lambda *_: ir,
            require=lambda *_: pytest.fail(),
            register=lambda *_: pytest.fail(),
        )
    receipt = deliver(
        conn,
        cmd,
        authorize=lambda *_: ir,
        require=lambda *_: "3" * 64,
        register=lambda _, r, sig, key: Handover(
            command_digest=key,
            decision_digest=sig,
            publication_id=uuid4(),
            artifact_id=uuid4(),
            file_digest="4" * 64,
            mode="formal",
        ),
    )
    assert receipt.command_digest == digest([cmd.model_dump(mode="json"), "3" * 64])
    for field in ("proof_id", "material_id", "run_id", "step_id", "report_id"):
        with pytest.raises(DomainError) as invalid:
            deliver(
                conn,
                cmd.model_copy(update={field: UUID(int=0)}),
                authorize=lambda *_: pytest.fail("缺失身份不得申请交付授权"),
                require=lambda *_: pytest.fail(),
                register=lambda *_: pytest.fail(),
            )
        assert invalid.value.code == ErrorCode.ACL_DENIED
    for field in ("publication_id", "artifact_id"):
        damaged = receipt.model_copy(update={field: UUID(int=0)})
        with pytest.raises(DomainError) as missing:
            deliver(
                conn,
                cmd,
                authorize=lambda *_: ir,
                require=lambda *_: "3" * 64,
                register=lambda *_, damaged=damaged: damaged,
            )
        assert missing.value.code == ErrorCode.RECOVERY_REQUIRED
    with pytest.raises(DomainError) as err:
        deliver(
            conn,
            cmd.model_copy(update={"step_id": uuid4()}),
            authorize=lambda *_: ir,
            require=lambda *_: "3" * 64,
            register=lambda *_: receipt,
        )
    assert err.value.code == ErrorCode.RECOVERY_REQUIRED


@pytest.mark.parametrize("change", ["revoked", "graph", "decision", "same"])
def test_release_and_signature_still_valid_at_registration(change: str) -> None:
    """长时间审核后必须继续持有执行权及有效签核。

    不得把已失效声明与其他图的出件流程合并为正式成果。
    """
    ir = prepare_delivery(
        uuid4(),
        define("hybrid"),
        Compiler(enabled(), resolve=lambda _, n: grant(n)),
        lambda _: True,
    )
    cmd = Delivery(
        tenant_id=uuid4(),
        project_id=uuid4(),
        run_id=uuid4(),
        step_id=uuid4(),
        node_id="deliver",
        ir_digest=ir.fingerprint(),
        material_id=uuid4(),
        material_digest="1" * 64,
        proof_id=uuid4(),
        proof_digest="2" * 64,
        report_id=uuid4(),
        format="docx",
    )
    signatures = []
    published = []

    def authorize(*_):
        """读取执行授权。

        返回首次读取后更新的图，或报告撤权。
        """
        if signatures and change == "revoked":
            raise DomainError(ErrorCode.ACL_DENIED, "已撤权")
        if signatures and change == "graph":
            return ir.model_copy(update={"workflow_id": uuid4()})
        return ir

    def require(*_):
        """复核当前审核结论。

        同一材料只有固定审批摘要可以用于本次命令。
        """
        signatures.append(1)
        return ("4" if len(signatures) > 1 and change == "decision" else "3") * 64

    def register(conn, request, sig, key):
        """仅合成结果引用。

        检查被拒绝时根本没有进入登记端口。
        """
        published.append(key)
        return Handover(
            command_digest=key,
            decision_digest=sig,
            publication_id=uuid4(),
            artifact_id=uuid4(),
            file_digest="4" * 64,
            mode="formal",
        )

    ports = dict(authorize=authorize, require=require, register=register)
    conn = cast(Connection, object())
    if change == "same":
        assert deliver(conn, cmd, **ports).mode == "formal"
        assert len(published) == 1
    else:
        with pytest.raises(DomainError) as err:
            deliver(conn, cmd, **ports)
        assert err.value.code == (
            ErrorCode.REVIEW_BLOCKED if change == "decision" else ErrorCode.ACL_DENIED
        )
        assert not published
