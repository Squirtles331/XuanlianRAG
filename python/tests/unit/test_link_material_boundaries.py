"""规划转草稿的离线端口边界。

核对业务依据在对象存储前后发生变化时，不得继续登记材料或审核。
"""

from contextlib import nullcontext
from types import SimpleNamespace
from uuid import uuid4

import pytest

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.engines.artifact.planning import PlannedDelivery
from industrial_ai.engines.writing.material import Outline, Reference, Section
from industrial_ai.engines.writing.snapshots import SnapshotBinding
from industrial_ai.industry.assets.planning import WritingRequest


@pytest.mark.parametrize(
    "case",
    ["identity", "database", "unbound", "changed", "digest", "disassociated", "timeout", "revoked"],
)
def test_no_registration_when_sources_change(case):
    """仅允许同一权限上下文、同一模板及明确绑定的候选进入材料库。

    授权方在快照读取或对象上传中途改变结论时，保留失败和可恢复语义。
    """
    template = Reference(ref=uuid4(), digest_hex="a" * 64)
    snapshot = Reference(ref=uuid4(), digest_hex="b" * 64)
    plan = Outline(
        template=template,
        snapshot=snapshot,
        sections=(Section(key="line", title="工况", required=("load",)),),
    )
    data = WritingRequest(
        run_id=uuid4(),
        material_id=uuid4(),
        industry="test",
        kind="presales",
        template_revision=template.ref,
        template_digest=template.digest_hex,
        snapshot_id=snapshot.ref,
        snapshot_digest=snapshot.digest_hex,
        requested_format="md",
    )
    access = SimpleNamespace(
        principal=SimpleNamespace(principal_id=uuid4()), authorize=lambda *_: None
    )
    engine = SimpleNamespace(begin=nullcontext)
    catalog = SimpleNamespace(access=access, engine=engine)
    saved = []

    def read(conn, actor, identifier, checksum, fields):
        """投影只能访问核定的快照与属性。

        缺失值按未知处理。
        """
        assert (actor, identifier, checksum, fields) == (
            access,
            snapshot.ref,
            snapshot.digest_hex,
            ("load",),
        )
        return {"load": (None, ())}

    def put(request, doc, key):
        """模拟对象端在候选登记前发生的边界故障。

        明确写入结果未知时不得继续。
        """
        assert request == data and doc.chapters[0].paragraphs[0].kind == "pending"
        saved.append(doc)
        if case == "timeout":
            raise TimeoutError
        return Reference(ref=uuid4(), digest_hex="c" * 64 if case == "digest" else doc.digest())

    def outline(request):
        """模拟模板授权在候选保存中发生变化。

        记录号不变但章节映射已变化也须阻断。
        """
        result = plan.model_dump(mode="json")
        if case == "changed" and saved:
            result["sections"][0]["title"] = "另一个标题"
        return result

    binding = SnapshotBinding(read, lambda *_: case != "revoked")
    store = SimpleNamespace(
        project=uuid4(),
        check=None if case == "unbound" else binding,
        create=lambda *_: pytest.fail("不应登记"),
        current=lambda *_: pytest.fail("不应读取"),
    )
    delivery = SimpleNamespace(
        store=store,
        access=None if case == "identity" else access,
        engine=None if case == "database" else engine,
        gate=SimpleNamespace(record=lambda *_: pytest.fail("不应审核")),
    )
    planning = SimpleNamespace(catalog=catalog, plan=outline)
    with pytest.raises(DomainError) as exc:
        PlannedDelivery(planning, delivery, put, lambda *_: case != "disassociated").produce(
            data, uuid4()
        )
    expected = {
        "identity": ErrorCode.ACL_DENIED,
        "database": ErrorCode.ACL_DENIED,
        "unbound": ErrorCode.DEPENDENCY_UNAVAILABLE,
        "timeout": ErrorCode.EFFECT_UNKNOWN,
        "revoked": ErrorCode.EVIDENCE_REVOKED,
    }
    assert exc.value.code == expected.get(case, ErrorCode.VERSION_CONFLICT)
    assert len(saved) == int(case in ("changed", "timeout", "digest", "disassociated"))
