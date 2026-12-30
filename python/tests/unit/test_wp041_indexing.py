"""WP-041 索引代际离线合同与控制分支。

仅对数据库和网络端口提供合成回执。执行实际 M15 的投递、对账和发布代码，
不请求外部模型，不把离线分支计作 PostgreSQL 或 Qdrant 集成。
"""

from contextlib import nullcontext
from hashlib import sha256
from types import SimpleNamespace
from unittest.mock import Mock, patch
from uuid import uuid4, uuid5

import pytest
from pydantic import ValidationError
from qdrant_client import QdrantClient, models
from sqlalchemy import Connection

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.knowledge.indexing.contracts import (
    DocumentScope,
    EmbeddingSpace,
    IndexGeneration,
    IndexOrigin,
    IndexSource,
    PointPage,
    SourceChunk,
    VectorPoint,
)
from industrial_ai.knowledge.indexing.publication import Publication
from industrial_ai.knowledge.indexing.qdrant import QdrantProjection, _search_filter
from industrial_ai.knowledge.indexing.reconcile import (
    decode_vector,
    encode_vector,
    payload,
    reconcile,
)
from industrial_ai.knowledge.indexing.repository import reserve, store_vectors
from industrial_ai.knowledge.indexing.service import IndexService


@pytest.fixture
def index():
    """构造已核验的单子片及确定的余弦向量。

    模型空间、业务原版、构建请求和投递点分别绑定不同身份。
    """
    space = EmbeddingSpace(
        profile_id=uuid4(),
        profile_revision=1,
        provider="fixture",
        model="external",
        model_revision="r1",
        name="test",
        dimensions=2,
        metric="cosine",
        security_domain=uuid4(),
    )
    scope = DocumentScope(
        tenant_id=uuid4(),
        project_id=uuid4(),
        knowledge_space_id=uuid4(),
        document_id=uuid4(),
        version_id=uuid4(),
        classification="D2_internal",
    )
    source = IndexOrigin(**scope.model_dump(), chunk_set_id=uuid4())
    request = uuid4()
    ref = uuid5(source.chunk_set_id, f"{space.space_id}/{request}")
    generation = IndexGeneration(
        **source.model_dump(),
        space_id=space.space_id,
        generation_id=ref,
        request_id=request,
        actor_id=uuid4(),
        trace_id=uuid4(),
        build_order=2,
        revision=2,
        state="VERIFIED",
        expected_count=1,
        actual_count=1,
        verification_ref=uuid5(ref, "report/2"),
    )
    body = "测试设备 3 kW"
    chunk = SourceChunk(
        ordinal=1,
        chunk_id=uuid4(),
        parent_id=uuid4(),
        text=body,
        content_hash=sha256(body.encode()).hexdigest(),
    )
    data = payload(generation, space, chunk.chunk_id, chunk.parent_id, 1, chunk.content_hash)
    point = VectorPoint(point_id=data.point_id, payload=data, vector=(0.6, 0.8))
    raw = encode_vector(space, (3.0, 4.0))
    vector = SimpleNamespace(
        point_id=point.point_id, vector=raw, vector_hash=sha256(raw).hexdigest()
    )
    return SimpleNamespace(
        space=space,
        scope=scope,
        source=source,
        g=generation,
        chunk=chunk,
        point=point,
        vector=vector,
    )


@pytest.mark.parametrize(
    "change",
    [
        {"security_domain": uuid4()},
        {"profile_revision": 2},
        {"model_revision": "r2"},
        {"dimensions": 3},
        {"metric": "dot"},
        {"provider": "another"},
    ],
)
def test_space_binding_cannot_fall_back(index, change) -> None:
    """TC-041-NEG 任何兼容域变化都必须创建新空间。

    不能将同维但不同安全域的查询放入现有代际过滤条件。
    """
    changed = EmbeddingSpace.model_validate(index.space.model_dump() | change)
    assert changed.space_id != index.g.space_id
    with pytest.raises(DomainError) as exc:
        _search_filter(changed, (index.g,))
    assert exc.value.code == ErrorCode.EMBED_SPACE_MISMATCH
    with pytest.raises(DomainError) as exc:
        payload(
            index.g,
            changed,
            index.chunk.chunk_id,
            index.chunk.parent_id,
            1,
            index.chunk.content_hash,
        )
    assert exc.value.code == ErrorCode.EMBED_SPACE_MISMATCH


def test_filtered_projection_and_unknown_receipt(index) -> None:
    """TC-041-POS 和 NEG 精确范围过滤、稳定点号及写入未知回执。

    验证适配器实际构造的 Qdrant 客户端参数，不创建会联网的客户端。
    """
    filters = _search_filter(index.space, (index.g,))
    conditions = {field.key: field.match.value for field in filters.should[0].must}
    assert conditions == index.source.model_dump(mode="json") | {
        "generation_id": str(index.g.generation_id),
        "space_id": str(index.space.space_id),
        "security_domain": str(index.space.security_domain),
    }
    client = Mock(spec=QdrantClient, cloud_inference=False)
    client.upsert.return_value.status = models.UpdateStatus.COMPLETED
    target = QdrantProjection(client)
    target.upsert(index.space, (index.point,))
    params = client.upsert.call_args.kwargs
    assert params["wait"] and params["ordering"] == models.WriteOrdering.STRONG
    row = params["points"][0]
    assert row.id == str(uuid5(index.g.generation_id, str(index.chunk.chunk_id)))
    assert row.payload == index.point.payload.model_dump(mode="json")
    assert index.chunk.text not in str(row.payload)
    with pytest.raises(DomainError) as exc:
        target.upsert(index.space, (index.point, index.point))
    assert exc.value.code == ErrorCode.VERSION_CONFLICT
    assert client.upsert.call_count == 1
    client.upsert.side_effect = TimeoutError("private-endpoint")
    with pytest.raises(DomainError) as exc:
        target.upsert(index.space, (index.point,))
    assert exc.value.code == ErrorCode.EFFECT_UNKNOWN
    assert "private-endpoint" not in str(exc.value)


@pytest.mark.parametrize("reuse", [False, True])
def test_authorized_reuse_and_lexical_intent(index, reuse) -> None:
    """TC-041-POS 仅授权后才查找和使用已核验的历史向量。

    检查两条路径均登记词法意图且仅未复用的子片产生模型输入。
    """
    conn = Mock(spec=Connection)
    cache = SimpleNamespace(
        **vars(index.vector),
        chunk_id=index.chunk.chunk_id,
        input_hash=index.point.payload.input_hash,
        generation_id=uuid4(),
    )
    conn.execute.side_effect = [[], [cache], None] if reuse else [[], None]
    conn.scalar.return_value = 1
    batch = reserve(conn, index.g, index.space, (index.chunk,), uuid4(), reuse=reuse)
    sql, rows = conn.execute.call_args.args
    assert "to_tsvector" in str(sql)
    assert rows[0]["point"] == index.point.point_id
    if reuse:
        assert batch is None
        assert rows[0]["state"] == "EMBEDDED" and rows[0]["reused"] == cache.generation_id
        assert rows[0]["vector"] == cache.vector
    else:
        assert batch.texts == (index.chunk.text,)
        assert rows[0]["state"] == "REQUESTED" and rows[0]["reused"] is None
        with pytest.raises(DomainError) as exc:
            store_vectors(conn, index.space, batch, ((1.0,),))
        assert exc.value.code == ErrorCode.EMBED_SPACE_MISMATCH
        assert conn.execute.call_count == 2


def test_restricted_and_pending_never_resubmit(index) -> None:
    """TC-041-NEG 受限输入和未知结果不得再次登记模型请求。

    历史回执摘要损坏进入恢复流程，不能用重新付费消除不确定性。
    """
    conn = Mock(spec=Connection)
    conn.execute.return_value = []
    restricted = index.g.model_copy(update={"classification": "D3_restricted"})
    with pytest.raises(DomainError) as exc:
        reserve(conn, restricted, index.space, (index.chunk,), uuid4(), reuse=False)
    assert exc.value.code == ErrorCode.DATA_RESTRICTED
    conn.execute.return_value = [
        SimpleNamespace(
            chunk_id=index.chunk.chunk_id,
            input_hash=index.point.payload.input_hash,
            state="REQUESTED",
        )
    ]
    with pytest.raises(DomainError) as exc:
        reserve(conn, index.g, index.space, (index.chunk,), uuid4(), reuse=False)
    assert exc.value.code == ErrorCode.EFFECT_UNKNOWN
    assert conn.execute.call_count == 2
    with pytest.raises(DomainError) as exc:
        decode_vector(index.space, index.vector.vector, "0" * 64)
    assert exc.value.code == ErrorCode.RECOVERY_REQUIRED
    with pytest.raises(ValidationError):
        IndexGeneration.model_validate(index.g.model_dump() | {"actual_count": 0})


@pytest.mark.parametrize("mode", ["allowed", "unbound", "revoked"])
def test_lexical_requires_live_binding(index, mode) -> None:
    """TC-041-POS 和 NEG 词法检索必须有主库活动绑定及当前读取许可。

    核对拒绝路径不继续读取命中，成功时也只返回受权定位。
    """
    conn = Mock(spec=Connection)
    row = Mock()
    row.mappings.return_value.first.return_value = (
        None if mode == "unbound" else index.source.model_dump()
    )
    hit = SimpleNamespace(chunk_id=index.chunk.chunk_id, parent_id=index.chunk.parent_id, score=1.0)
    conn.execute.side_effect = [row, [hit]]
    service = IndexService(
        source=Mock(),
        scope=lambda *_: nullcontext((conn, index.g.actor_id, uuid4())),
        resolve=Mock(),
        space=index.space,
        embed=Mock(),
        batch_limit=1,
        input_limit=10,
        target=Mock(),
        policy=lambda *args: args[-1] == "read" and mode != "revoked",
        reject=Mock(),
    )
    args = (
        index.g.document_id,
        index.g.version_id,
        index.g.chunk_set_id,
        index.g.generation_id,
        "设备",
    )
    if mode == "allowed":
        (result,) = service.lexical(*args)
        assert result.chunk_id == hit.chunk_id and result.generation_id == index.g.generation_id
        assert "plainto_tsquery" in str(conn.execute.call_args.args[0])
    else:
        with pytest.raises(DomainError) as exc:
            service.lexical(*args)
        assert exc.value.code == (
            ErrorCode.INDEX_NOT_READY if mode == "unbound" else ErrorCode.ACL_DENIED
        )
        assert conn.execute.call_count == 1


def inventory(index):
    """提供单子片词法和向量行。

    让实际对账逻辑独立推导可发布状态，保留归一化前的向量回执。
    """
    rows = Mock()
    rows.all.return_value = [
        SimpleNamespace(
            **index.chunk.model_dump(),
            point_id=index.point.point_id,
            input_hash=index.point.payload.input_hash,
            valid=True,
        )
    ]
    return rows, [index.vector]


@pytest.mark.parametrize("mode", ["ok", "late_revoke", "timeout", "wrong_dimensions"])
def test_resume_build_controls_and_receipts(index, mode) -> None:
    """TC-041-POS 和 NEG 在未发布候选上恢复构建并重查复用许可。

    数据库、网关和投影均为离线边界。实际构建流程负责批次、复用、
    回执校验与对账，只有成功核验才能登记候选通过事件。
    """
    source = IndexSource(**index.source.model_dump(), chunks=(index.chunk,))
    pending = index.g.model_dump() | dict(
        id=index.g.generation_id,
        config=index.space.model_dump(),
        state="BUILDING",
        revision=1,
        actual_count=None,
        verification_ref=None,
    )
    building = Mock()
    building.mappings.return_value.first.return_value = pending
    conn = Mock(spec=Connection)
    # 使用已有请求继续构建。旧代际只在持有复用许可时提供候选数值。
    reuse = mode == "late_revoke"
    cache = SimpleNamespace(
        **vars(index.vector),
        chunk_id=index.chunk.chunk_id,
        input_hash=index.point.payload.input_hash,
        generation_id=uuid4(),
    )
    history = Mock()
    history.scalars.return_value.all.return_value = ["VERIFIED"] if reuse else []
    stored = SimpleNamespace(
        **vars(index.vector),
        chunk_id=index.chunk.chunk_id,
        input_hash=index.point.payload.input_hash,
        state="EMBEDDED",
        batch_id=uuid4(),
        reused_from=None,
    )
    changed = Mock()
    changed.scalars.return_value = [index.point.point_id]
    verified = Mock()
    verified.mappings.return_value.first.return_value = index.g.model_dump() | dict(
        id=index.g.generation_id,
        config=index.space.model_dump(),
        verification=dict(
            generation_id=index.g.generation_id,
            expected_count=1,
            actual_count=1,
            matched_count=1,
            missing_count=0,
            orphan_count=0,
            mismatch_count=0,
            duplicate_count=0,
            source_pages=1,
            target_pages=1,
            samples_checked=1,
            sample_failures=0,
            elapsed_ms=1,
        ),
    )
    conn.scalar.side_effect = [None, index.g.generation_id, 1, 1, True, 1, index.g.generation_id]
    conn.execute.side_effect = [
        None,
        building,
        building,
        building,
        [],
        *([[cache], None] if reuse else [None, building, Mock(rowcount=1)]),
        building,
        history,
        [stored],
        changed,
        building,
        *inventory(index),
        verified,
    ]
    target = Mock(spec=QdrantProjection)
    target.scroll.return_value = PointPage(points=(index.point,), next_cursor=None)
    target.probe.return_value = True
    embed = Mock(return_value=((1.0,),) if mode == "wrong_dimensions" else ((3.0, 4.0),))
    if mode == "timeout":
        embed.side_effect = TimeoutError("private-endpoint")
    reject = Mock()
    allowed = iter([reuse, False])
    service = IndexService(
        source=lambda *_: nullcontext((conn, source, index.g.actor_id, index.g.trace_id)),
        scope=lambda *_: nullcontext((conn, index.g.actor_id, index.g.trace_id)),
        resolve=Mock(),
        space=index.space,
        embed=embed,
        batch_limit=1,
        input_limit=1024,
        target=target,
        policy=lambda *args: next(allowed) if args[-1] == "reuse" else True,
        reject=reject,
    )
    args = (index.g.document_id, index.g.version_id, index.g.chunk_set_id)
    with (
        patch("industrial_ai.knowledge.indexing.repository.Session"),
        patch("industrial_ai.knowledge.indexing.repository.OutboxRelay.enqueue") as enqueue,
    ):
        if mode == "ok":
            assert service.build(*args, request_id=index.g.request_id, checkpoint=Mock()) == index.g
            assert embed.call_args.args[1].texts == (index.chunk.text,)
            assert target.upsert.call_args.args[1][0].vector == (3.0, 4.0)
            assert enqueue.call_args.args[6] == "knowledge.index_verified"
            return
        with pytest.raises(DomainError) as exc:
            service.build(*args, request_id=index.g.request_id, checkpoint=Mock())
        assert (
            exc.value.code
            == {
                "timeout": ErrorCode.EFFECT_UNKNOWN,
                "wrong_dimensions": ErrorCode.EMBED_SPACE_MISMATCH,
                "late_revoke": ErrorCode.ACL_DENIED,
            }[mode]
        )
        if mode == "timeout":
            reject.assert_called_once_with(index.g.version_id, ErrorCode.EFFECT_UNKNOWN)
        if reuse:
            embed.assert_not_called()
        target.upsert.assert_not_called()
        enqueue.assert_not_called()


@pytest.mark.parametrize("mode", ["passed", "drift", "hidden", "approval", "stale", "cas"])
def test_generation_switch_reconciles_before_cas(index, mode) -> None:
    """TC-041-POS 和 NEG 锁内重读、双向对账、抽查及复签均成功才可切换。

    向量值漂移、抽查不可见、审批撤销、迟到和更新冲突分别核对错误码与写入次数。
    """
    conn = Mock(spec=Connection)
    target = Mock(spec=QdrantProjection)
    point = (
        index.point.model_copy(update={"vector": (1.0, 0.0)}) if mode == "drift" else index.point
    )
    target.scroll.return_value = PointPage(points=(point,), next_cursor=None)
    target.probe.return_value = mode != "hidden"
    conn.execute.side_effect = inventory(index)
    report = reconcile(conn, index.g, index.space, target, lambda: None)
    assert report.passed == (mode not in {"drift", "hidden"})
    assert report.mismatch_count == int(mode == "drift")
    assert report.sample_failures == int(mode == "hidden")
    previous = uuid4()
    current = Mock()
    current.first.return_value = SimpleNamespace(
        generation_id=previous, build_order=3 if mode == "stale" else 1, revision=7
    )
    # 上次核验已通过，发布前需重新拉取远程投影，不能直接复用这份旧结果。
    verified = report.model_dump() | dict(
        matched_count=1, mismatch_count=0, samples_checked=1, sample_failures=0
    )
    saved = Mock()
    saved.mappings.return_value.first.return_value = index.g.model_dump() | dict(
        id=index.g.generation_id, config=index.space.model_dump(), verification=verified
    )
    conn.execute.side_effect = [current, saved, *inventory(index)]
    conn.scalar.side_effect = [True, None if mode == "cas" else index.g.generation_id]
    receipt = uuid4()
    approval = Mock(side_effect=[receipt, None if mode == "approval" else receipt])
    publication = Publication(
        actor=index.g.actor_id,
        trace=index.g.trace_id,
        approve=approval,
        policy=lambda *args: args[-1] == "verify",
        target=target,
    )
    args = (conn, index.scope, index.g.generation_id, previous)
    if mode == "passed":
        assert publication.activate(*args) == (index.g.generation_id, receipt)
        assert approval.call_args.args[-1] == receipt
        assert conn.scalar.call_args.args[1]["revision"] == 7
        assert conn.scalar.call_args.args[1]["prior"] == previous
    else:
        with pytest.raises(DomainError) as exc:
            publication.activate(*args)
        assert (
            exc.value.code
            == {
                "drift": ErrorCode.INDEX_NOT_READY,
                "hidden": ErrorCode.INDEX_NOT_READY,
                "approval": ErrorCode.APPROVAL_REQUIRED,
                "stale": ErrorCode.STALE_FENCE,
                "cas": ErrorCode.VERSION_CONFLICT,
            }[mode]
        )
        assert conn.scalar.call_count == (2 if mode == "cas" else 1)
