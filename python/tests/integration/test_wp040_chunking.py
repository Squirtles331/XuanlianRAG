"""WP-040 父子切片的 PostgreSQL 和 ASGI 集成验证。

虚构文件经目录、扫描回执、解析和清洗进入生产切片端口。权限、投递和事务
均由真实组件执行，不能借助预先写好的切片证明自身正确。
"""

import hashlib
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from threading import Barrier, get_ident
from uuid import uuid4

import pytest
from sqlalchemy import event, text
from sqlalchemy.exc import IntegrityError

from industrial_ai.bootstrap.knowledge import build_chunker
from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.knowledge.catalog.contracts import AddVersion, ShareSpace
from industrial_ai.knowledge.chunking.evidence import EvidenceRef, read_children, read_evidence
from industrial_ai.knowledge.chunking.planning import Strategy
from industrial_ai.knowledge.cleaning.contracts import ReviewCommand
from tests.contract.test_wp038_pdf import sample_pdf
from tests.integration.test_wp019_registry import _RegistryFixture
from tests.integration.test_wp019_registry import fx as fx
from tests.integration.test_wp037_catalog import _command, _fails, _file
from tests.integration.test_wp037_catalog import env as env
from tests.integration.test_wp038_parser import _parser, _ready, _upload
from tests.integration.test_wp039_cleaning import (
    _TEXT,
    _cleaner,
    _client,
    _parsed,
    _parsed_event,
    _review,
)

pytestmark = [pytest.mark.integration, pytest.mark.contract]


def _chunker(env):
    """在当前可信请求上下文装配切片服务。

    使用与原件目录相同的身份、授权边界和连接池。
    """
    who = env.identity
    return build_chunker(who.engine, who.access, env.catalog)


def _message(env, ir, operation="knowledge.cleaned"):
    """按清洗版本精确寻找已登记的清洗或处置事件。

    人工处置以处置编号为聚合键，需要经清洗外键核实归属。
    """
    with env.identity.engine.begin() as conn:
        return conn.execute(
            text("""
                SELECT e.event_id::uuid FROM outbox_event e
                JOIN outbox_delivery d ON d.tenant_id=e.tenant_id AND d.event_id=e.event_id
                WHERE e.tenant_id=:tenant AND e.operation=:operation AND d.target='knowledge'
                  AND ((e.aggregate_type='clean_revision' AND e.aggregate_id=:clean)
                    OR (e.aggregate_type='clean_review' AND e.aggregate_id IN (
                        SELECT id FROM clean_review WHERE tenant_id=:tenant AND clean_id=:clean)))
            """),
            dict(tenant=env.identity.tenant, operation=operation, clean=ir.clean_id),
        ).scalar_one()


def _counts(env):
    """从数据库独立核对当前租户的集合、切片、成功事件及投递数。

    每例独享身份，失败后出现任意一条残留记录均会被识别。
    """
    with env.identity.engine.begin() as conn:
        return tuple(
            conn.execute(
                text("""
                    SELECT
                    (SELECT count(*) FROM chunk_set WHERE tenant_id=:t),
                    (SELECT count(*) FROM chunk c JOIN chunk_set s ON s.id=c.chunk_set_id
                     WHERE s.tenant_id=:t),
                    (SELECT count(*) FROM outbox_event WHERE tenant_id=:t
                     AND aggregate_type='chunk_set' AND operation='knowledge.chunked'),
                    (SELECT count(*) FROM outbox_delivery d JOIN outbox_event e
                     ON d.event_id=e.event_id AND d.tenant_id=e.tenant_id
                     WHERE e.tenant_id=:t AND e.aggregate_type='chunk_set')
                """),
                dict(t=env.identity.tenant),
            ).one()
        )


def _clean(env, data=_TEXT):
    """生成没有待复核问题的清洗修订。

    使用真实上游事件，任何新增异常都应在进入切片前暴露。
    """
    parsed = _parsed(env, data=data)
    ir = _cleaner(env).consume(_parsed_event(env, parsed))
    assert not ir.issues
    return ir


def _assert_parent_rejected(env, result, parent_id):
    """保留真实子片的安全域、正文和计量，只替换父引用。

    生成新编号及序号以排除唯一键冲突，要求数据库明确报告同集父级外键失败。
    即便约束意外放行也在事务内触发断言，使异常记录一并回滚。
    """
    with pytest.raises(IntegrityError) as error, env.identity.engine.begin() as conn:
        conn.execute(
            text("""
                INSERT INTO chunk(chunk_set_id,chunk_id,tenant_id,project_id,document_id,
                    version_id,classification,kind,ordinal,parent_id,content_hash,token_count,
                    body,locator,headings,warnings)
                SELECT chunk_set_id,:new,tenant_id,project_id,document_id,version_id,
                    classification,kind,:ordinal,:parent,content_hash,token_count,
                    body,locator,headings,warnings FROM chunk
                WHERE chunk_set_id=:id AND chunk_id=:child
            """),
            dict(
                id=result.chunk_set_id,
                child=result.children[0].chunk_id,
                new=uuid4(),
                ordinal=len(result.children) + 1,
                parent=parent_id,
            ),
        )
        pytest.fail("无效父引用被数据库接受")
    assert error.value.orig.diag.constraint_name == "fk_chunk_parent"


def test_tc040_chain_links_each_chunk_to_its_immutable_source(env):
    """从未清洗到切片完成，定位同一原始版本并核对字符区间。

    反查清洗前的文本可识别去空格后仍错误沿用清洗偏移的回归。
    """
    parsed = _parsed(env)
    doc, vid = parsed.document_id, parsed.version_id
    service = _chunker(env)
    _fails(ErrorCode.NO_EVIDENCE, service.build, doc, vid)
    _fails(ErrorCode.ACL_DENIED, service.consume, _parsed_event(env, parsed))
    ir = _cleaner(env).clean(doc, vid)
    _fails(ErrorCode.NO_EVIDENCE, service.read, doc, vid)
    assert _counts(env) == (0, 0, 0, 0)
    result = service.consume(_message(env, ir))
    assert result == service.build(doc, vid) == service.read(doc, vid)
    assert (result.document_id, result.version_id, result.clean_id) == (doc, vid, ir.clean_id)
    (parent,) = result.parents
    (child,) = result.children
    assert parent.parent_id is None and child.parent_id == parent.chunk_id
    assert parent.chunk_id != child.chunk_id
    for item, kind in [(parent, "parent"), (child, "child")]:
        assert item.chunk_set_id == result.chunk_set_id and item.kind == kind
        assert item.text == _TEXT.decode().strip()
        assert item.token_count == len(item.text.encode())
        assert item.content_hash == hashlib.sha256(item.text.encode()).hexdigest()
        (span,) = item.spans
        assert span.locator == parsed.blocks[0].locator and span.cell is None
        assert item.text[span.start : span.end] == item.text
        assert ir.blocks[0].text[span.clean_start : span.clean_end] == item.text
        assert parsed.blocks[0].text[span.raw_start : span.raw_end] == item.text
    assert _counts(env) == (1, 2, 1, 1)


def test_tc040_read_evidence_checks_every_child_and_parent(env):
    """重排输入与回填输出都应按命中次序定位真实的切片来源。

    同一父块的子片逐条复核，明确拒绝时仅返回子片。矛盾授权、
    查错版本、摘要或父引用必须阻断整组，不能误配并继续交付。
    """
    source = _clean(env, data=("甲" * 210 + "乙" * 110).encode())
    result = _chunker(env).consume(_message(env, source))
    children = tuple(reversed(result.children))
    assert len(children) > 1 and len(result.parents) == 1
    refs = tuple(
        EvidenceRef(
            tenant_id=result.tenant_id,
            project_id=result.project_id,
            knowledge_space_id=result.space_id,
            document_id=result.document_id,
            version_id=result.version_id,
            classification=result.classification,
            chunk_set_id=result.chunk_set_id,
            chunk_id=child.chunk_id,
            parent_id=child.parent_id,
            ordinal=child.ordinal,
            content_hash=child.content_hash,
        )
        for child in children
    )
    checked = []
    with env.identity.engine.begin() as conn:
        assert read_children(conn, refs) == tuple(child.text for child in children)

        def allowed(current, ref):
            """核实权限端口对每个命中均使用调用方提供的事务。

            仅授权本次合成的测试引用。
            """
            assert current is conn
            checked.append(ref)
            return ref in refs

        records = read_evidence(conn, refs, authorize_parent=allowed)
        assert tuple(checked) == refs
        assert tuple(pair.child for pair in records) == children
        for pair in records:
            assert pair.parent == result.parents[0]
            assert (pair.source_ref, pair.parse_id, pair.clean_id) == (
                result.source_ref,
                result.parse_id,
                result.clean_id,
            )
        denied = read_evidence(conn, refs, authorize_parent=lambda *_: False)
        assert tuple(pair.child for pair in denied) == children
        assert all(pair.parent is None for pair in denied)
        _fails(
            ErrorCode.ACL_DENIED,
            read_evidence,
            conn,
            refs,
            authorize_parent=lambda _, ref: ref == refs[0],
        )
        _fails(ErrorCode.ACL_DENIED, read_children, conn, (refs[0], refs[0]))
        for error, changed in (
            (ErrorCode.RECOVERY_REQUIRED, replace(refs[-1], content_hash="a" * 64)),
            (ErrorCode.RECOVERY_REQUIRED, replace(refs[-1], parent_id=uuid4())),
            (ErrorCode.ACL_DENIED, replace(refs[-1], knowledge_space_id=uuid4())),
            (ErrorCode.ACL_DENIED, replace(refs[-1], version_id=uuid4())),
        ):
            bad = (*refs[:-1], changed)
            _fails(error, read_children, conn, bad)
            _fails(error, read_evidence, conn, bad, authorize_parent=lambda *_: True)


def test_strategy_changes_create_a_second_set_without_overwriting_history(env):
    """相同清洗来源按不同策略独立登记和重放。

    小样本的切片文字相同，只有策略改变，不能按内容摘要错误复用集合。
    """
    who = env.identity
    ir = _clean(env)
    message = _message(env, ir)
    default = _chunker(env)
    strategy = Strategy(child_tokens=300)
    alternate = build_chunker(who.engine, who.access, env.catalog, strategy=strategy)
    original = default.consume(message)
    _fails(ErrorCode.NO_EVIDENCE, alternate.read, ir.document_id, ir.version_id)
    revised = alternate.consume(message)
    assert revised.strategy == strategy != original.strategy
    assert revised.clean_id == original.clean_id == ir.clean_id
    assert revised.chunk_set_id != original.chunk_set_id
    assert revised.children[0].content_hash == original.children[0].content_hash
    assert revised.children[0].chunk_id != original.children[0].chunk_id
    assert default.read(ir.document_id, ir.version_id) == original == default.consume(message)
    assert alternate.read(ir.document_id, ir.version_id) == revised == alternate.consume(message)
    assert _counts(env) == (2, 4, 2, 2)


@pytest.mark.parametrize("decision", ["acknowledge", "request_correction"])
def test_pdf_review_controls_delivery_and_retains_coordinates(env, decision):
    """跨页表格必须先人工处置，要求纠正不能放行当前版本。

    对已阅版本，从两页子片逆查实体单元格，检验页码、行列和原始数值。
    """
    parsed = _parsed(env, "pdf", sample_pdf())
    doc, vid = parsed.document_id, parsed.version_id
    cleaner = _cleaner(env)
    ir = cleaner.clean(doc, vid)
    assert ir.issues
    service = _chunker(env)
    pending = _message(env, ir, "knowledge.clean_review_required")
    _fails(ErrorCode.REVIEW_BLOCKED, service.build, doc, vid)
    _fails(ErrorCode.ACL_DENIED, service.consume, pending)
    assert _counts(env) == (0, 0, 0, 0)
    command = ReviewCommand.model_validate(_review(ir, decision))
    cleaner.review(doc, command, uuid4().hex)
    message = _message(env, ir, "knowledge.clean_" + decision)
    _fails(ErrorCode.ACL_DENIED, service.consume, pending)
    if decision == "request_correction":
        _fails(ErrorCode.REVIEW_BLOCKED, service.build, doc, vid)
        _fails(ErrorCode.ACL_DENIED, service.consume, message)
        assert _counts(env) == (0, 0, 0, 0)
        return

    result = service.consume(message)
    assert result == service.read(doc, vid) == service.build(doc, vid)
    values = set()
    for child in result.children:
        for span in child.spans:
            if span.cell is None:
                continue
            block = parsed.blocks[span.order - 1]
            cell = block.cells[span.cell - 1]
            assert span.page == block.page and span.bbox
            assert (span.row, span.column) == (cell.row, cell.column)
            value = child.text[span.start : span.end]
            assert value == cell.text[span.raw_start : span.raw_end]
            values.add((span.page, value))
    assert {(1, "设备"), (1, "-12.50"), (2, "材料"), (2, "0.00")} <= values
    assert _counts(env) == (1, len(result.parents) + len(result.children), 1, 1)


def test_duplicate_delivery_and_immutable_relational_links(env):
    """同步消费同一投递，数据库只能产生一份集合和一条后续消息。

    检查实际外键和防修改触发器，避免应用模型暂时掩盖数据库中的无效父引用。
    """
    ir = _clean(env)
    message = _message(env, ir)
    barrier = Barrier(2, timeout=10)

    def run(_):
        """独立装配消费者后再同时开始。

        两个工作线程不共享服务实例。
        """
        service = _chunker(env)
        barrier.wait()
        return service.consume(message)

    with ThreadPoolExecutor(2) as pool:
        left, right = pool.map(run, range(2))
    assert left == right == _chunker(env).consume(message)
    assert _counts(env) == (1, 2, 1, 1)
    who = env.identity
    with who.engine.begin() as conn:
        linked = conn.execute(
            text("""
                SELECT c.chunk_id, p.chunk_id, c.parent_kind, p.kind, e.aggregate_id
                FROM chunk c JOIN chunk p
                  ON p.chunk_set_id=c.chunk_set_id AND p.chunk_id=c.parent_id
                JOIN outbox_event e ON e.tenant_id=:tenant AND e.aggregate_id=c.chunk_set_id
                  AND e.aggregate_type='chunk_set' AND e.operation='knowledge.chunked'
                WHERE c.chunk_set_id=:id AND c.kind='child'
            """),
            dict(tenant=who.tenant, id=left.chunk_set_id),
        ).one()
        assert tuple(linked) == (
            left.children[0].chunk_id,
            left.parents[0].chunk_id,
            "parent",
            "parent",
            left.chunk_set_id,
        )
    _assert_parent_rejected(env, left, left.children[0].chunk_id)
    for statement in (
        "UPDATE chunk_set SET clean_id=clean_id WHERE id=:id",
        "UPDATE chunk SET parent_id=parent_id WHERE chunk_set_id=:id",
        "DELETE FROM chunk WHERE chunk_set_id=:id AND kind='child'",
    ):
        with pytest.raises(IntegrityError), who.engine.begin() as conn:
            conn.execute(text(statement), dict(id=left.chunk_set_id))
    assert _chunker(env).read(ir.document_id, ir.version_id) == left


@pytest.mark.recovery
@pytest.mark.security
@pytest.mark.parametrize("failure", [ErrorCode.STALE_FENCE, ErrorCode.ACL_DENIED])
def test_late_cancellation_or_revocation_leaves_no_partial_set(env, failure):
    """在实际写入投递之后撤销租约或修改权限。

    集合、片段、事件及投递应共同回滚，重放仍要复查当前权限和租约。
    """
    ir = _clean(env)
    message = _message(env, ir)
    service = _chunker(env)
    who = env.identity
    engine = who.engine
    owner = get_ident()
    inserted = False

    def observe(conn, cursor, statement, parameters, context, executemany):
        """只观察本线程已成功执行的写语句。

        不记录 SQL 参数，避免测试日志出现文档正文。
        """
        nonlocal inserted
        if (
            inserted
            or get_ident() != owner
            or "INSERT INTO OUTBOX_DELIVERY" not in statement.upper()
        ):
            return
        inserted = True
        if failure == ErrorCode.ACL_DENIED:
            # 使用独立连接提交拒绝策略，模拟业务提交之前发生的实时撤权。
            # 新增授权版本不会修改当前事务持有共享锁的旧行。
            with engine.begin() as other:
                other.execute(
                    text("""
                        INSERT INTO resource_acl(
                            id,tenant_id,project_id,resource_id,subject_id,actions,policy_revision)
                        VALUES(:id,:tenant,:project,:doc,:actor,'[]',2)
                    """),
                    dict(
                        id=uuid4(),
                        tenant=who.tenant,
                        project=who.project,
                        doc=ir.document_id,
                        actor=who.actor,
                    ),
                )

    def fence():
        """确认片段写入后才触发取消。

        不依赖内部调用检查点的次数。
        """
        if inserted and failure == ErrorCode.STALE_FENCE:
            raise DomainError(ErrorCode.STALE_FENCE, "切片租约已失效")

    event.listen(engine, "after_cursor_execute", observe)
    try:
        _fails(failure, service.consume, message, checkpoint=fence)
    finally:
        event.remove(engine, "after_cursor_execute", observe)
    assert inserted and _counts(env) == (0, 0, 0, 0)
    if failure == ErrorCode.ACL_DENIED:
        _fails(ErrorCode.ACL_DENIED, service.consume, message)
        assert _counts(env) == (0, 0, 0, 0)
        return
    result = service.consume(message)
    _fails(ErrorCode.STALE_FENCE, service.build, ir.document_id, ir.version_id, checkpoint=fence)
    assert result == service.read(ir.document_id, ir.version_id)
    assert _counts(env) == (1, 2, 1, 1)


@pytest.mark.security
@pytest.mark.parametrize("same_tenant", [False, True], ids=["tenant", "project"])
def test_other_scope_cannot_build_read_or_replay(env, same_tenant):
    """即使已知原版、事件和切片标识也不能跨域访问。

    在异项目中为同一主体显式发放对应资源的权限，确保验证的是项目隔离。
    """
    who = env.identity
    ir = _clean(env)
    message = _message(env, ir)
    _chunker(env).consume(message)
    other = _RegistryFixture(who.engine)
    if same_tenant:
        other.tenant, other.actor = who.tenant, who.actor
        other.grant(other.project)
    for ref in (ir.space_id, ir.document_id):
        other.grant(ref)
    access = other.authenticate(who.engine, other.jti, uuid4())
    denied = build_chunker(who.engine, access, env.make(who.engine, access))
    _fails(ErrorCode.ACL_DENIED, denied.consume, message)
    for operation in (denied.build, denied.read):
        _fails(ErrorCode.ACL_DENIED, operation, ir.document_id, ir.version_id)
    assert _counts(env) == (1, 2, 1, 1)


@pytest.mark.security
def test_published_reader_cannot_replay_owner_event_or_bypass_unbinding(env):
    """被共享主体只可读取已经发布的内容。

    保留底层资源权限并撤回空间共享，读端仍须立即失效。
    """
    who = env.identity
    version = _ready(env, _upload(env, "txt", _TEXT))
    doc, vid = version.document_id, version.version_id
    _parser(env).parse(doc, vid)
    ir = _cleaner(env).clean(doc, vid)
    message = _message(env, ir)
    result = _chunker(env).consume(message)
    env.catalog.publish(doc, _command(version), uuid4().hex)
    reader = _RegistryFixture(who.engine)
    reader.tenant, reader.project = who.tenant, who.project
    for ref in (who.project, version.space_id, doc):
        reader.grant(ref)
    access = reader.authenticate(who.engine, reader.jti, uuid4())
    other = build_chunker(who.engine, access, env.make(who.engine, access))
    _fails(ErrorCode.ACL_DENIED, other.read, doc, vid)
    env.catalog.bind(
        version.space_id,
        ShareSpace(subject_id=reader.actor, active=True, expected_revision=1),
        uuid4().hex,
    )
    assert other.read(doc, vid) == result
    _fails(ErrorCode.ACL_DENIED, other.consume, message)
    _fails(ErrorCode.ACL_DENIED, other.build, doc, vid)
    env.catalog.bind(
        version.space_id,
        ShareSpace(subject_id=reader.actor, active=False, expected_revision=2),
        uuid4().hex,
    )
    _fails(ErrorCode.ACL_DENIED, other.read, doc, vid)
    assert _counts(env) == (1, 2, 1, 1)


@pytest.mark.security
def test_identical_bytes_never_share_chunk_ids_or_cursors_across_versions(env):
    """同文档新版本即使字节相同，也必须重新绑定清洗修订和切片。

    旧版的父编号和游标不能用于新版，删除文档后旧版本同样不可再读取。
    """
    first = _ready(env, _upload(env, "txt", _TEXT))
    doc = first.document_id
    service = _chunker(env)
    _parser(env).parse(doc, first.version_id)
    old = _cleaner(env).clean(doc, first.version_id)
    original = service.consume(_message(env, old))
    data = AddVersion(expected_revision=first.revision, **_file(_TEXT))
    second = _ready(env, env.catalog.add_version(doc, data, uuid4().hex))
    _fails(ErrorCode.NO_EVIDENCE, service.read, doc, second.version_id)
    _parser(env).parse(doc, second.version_id)
    new = _cleaner(env).clean(doc, second.version_id)
    current = service.consume(_message(env, new))
    assert original == service.read(doc, first.version_id)
    assert old.clean_id != new.clean_id and original.chunk_set_id != current.chunk_set_id
    assert original.children[0].content_hash == current.children[0].content_hash
    assert original.children[0].chunk_id != current.children[0].chunk_id
    assert original.parents[0].chunk_id != current.parents[0].chunk_id
    _assert_parent_rejected(env, current, original.parents[0].chunk_id)
    with _client(env) as api:
        path = f"/api/v1/documents/{doc}/chunks"
        for field, value in (
            ("cursor", original.children[0].chunk_id),
            ("parent_id", original.parents[0].chunk_id),
        ):
            response = api.get(
                path, params={"version_id": str(second.version_id), field: str(value)}
            )
            assert response.status_code == 403 and response.json()["code"] == "ACL_DENIED"
            assert "AX-007" not in response.text
    env.catalog.delete(doc, _command(second), uuid4().hex)
    for ir in (old, new):
        _fails(ErrorCode.ACL_DENIED, service.read, doc, ir.version_id)
        _fails(ErrorCode.ACL_DENIED, service.consume, _message(env, ir))
    assert _counts(env) == (2, 4, 2, 2)


@pytest.mark.recovery
def test_missing_original_blocks_reads_and_replay_until_restored(env):
    """临时移走本例独享的虚构文件，已保存切片不能作为独立授权来源。

    即使断言失败也要恢复原件，以便复测时区分对象缺失和切片损坏。
    """
    ir = _clean(env)
    service = _chunker(env)
    message = _message(env, ir)
    result = service.consume(message)
    (blob,) = env.root.rglob("*.blob")
    temporary = blob.with_suffix(".unavailable")
    blob.rename(temporary)
    try:
        _fails(ErrorCode.RECOVERY_REQUIRED, service.consume, message)
        _fails(ErrorCode.RECOVERY_REQUIRED, service.read, ir.document_id, ir.version_id)
        with _client(env) as api:
            response = api.get(
                f"/api/v1/documents/{ir.document_id}/chunks",
                params={"version_id": str(ir.version_id)},
            )
            assert response.status_code == 503 and response.json()["code"] == "RECOVERY_REQUIRED"
            assert "AX-007" not in response.text
    finally:
        temporary.rename(blob)
    assert service.consume(message) == result and _counts(env) == (1, 2, 1, 1)


@pytest.mark.security
@pytest.mark.e2e
def test_chunk_preview_paginates_by_parent_and_rechecks_acl(env, caplog, monkeypatch):
    """真实 ASGI 请求逐页读取子片，只能得到指定父编号下的结果。

    响应不输出内部摘要，撤权后使用此前有效的游标也必须重新鉴权。
    """
    raw = "\n".join(
        f"设备 AX-{i:04d} 的偏差为 -12.50%，不得擅自改变投料量。" for i in range(1, 36)
    ).encode()
    ir = _clean(env, raw)
    doc, vid = ir.document_id, ir.version_id
    path = f"/api/v1/documents/{doc}/chunks"
    args = {"version_id": str(vid)}
    service = _chunker(env)
    message = _message(env, ir)
    with _client(env) as api:
        assert api.get(path, params=args).json()["code"] == "NO_EVIDENCE"
        assert _counts(env) == (0, 0, 0, 0)
        result = service.consume(message)
        assert len(result.parents) >= 2
        parents = api.get(path, params={**args, "kind": "parent", "limit": 100})
        assert parents.status_code == 200 and parents.headers["cache-control"] == "no-store"
        assert [item["chunk_id"] for item in parents.json()["items"]] == [
            str(parent.chunk_id) for parent in result.parents
        ]
        # 缩小本地响应目标，仅保留完整的一条父片，使用原游标继续，不能重读首项。
        with monkeypatch.context() as budget:
            budget.setattr("industrial_ai.knowledge.chunking.service._PAGE_TARGET_BYTES", 1)
            first = api.get(path, params={**args, "kind": "parent", "limit": 100}).json()
            assert [x["chunk_id"] for x in first["items"]] == [str(result.parents[0].chunk_id)]
            after = api.get(
                path,
                params={**args, "kind": "parent", "limit": 100, "cursor": first["next_cursor"]},
            ).json()
            assert [x["chunk_id"] for x in after["items"]] == [str(result.parents[1].chunk_id)]
        parent_id = result.parents[0].chunk_id
        children = [child for child in result.children if child.parent_id == parent_id]
        assert 1 < len(children) < len(result.children)
        filtered = {**args, "parent_id": str(parent_id), "limit": 1}
        query = filtered.copy()
        for index, child in enumerate(children):
            response = api.get(path, params=query)
            assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
            page = response.json()
            assert page["chunk_set_id"] == str(result.chunk_set_id)
            assert page["version_id"] == str(vid)
            (item,) = page["items"]
            assert item["kind"] == "child" and item["parent_id"] == str(parent_id)
            assert item["chunk_id"] == str(child.chunk_id) and item["text"] == child.text
            assert item["token_count"] == child.token_count and item["spans"]
            for secret in ("content_hash", "clean_digest", child.content_hash, result.clean_digest):
                assert secret not in response.text
            if index + 1 < len(children):
                assert page["next_cursor"] == str(child.chunk_id)
                query["cursor"] = page["next_cursor"]
            else:
                assert page["next_cursor"] is None

        for bad in (
            {},
            {**args, "limit": 0},
            {**args, "limit": 101},
            {**args, "kind": "all"},
            {**filtered, "kind": "parent"},
        ):
            assert api.get(path, params=bad).status_code == 422
        env.identity.remove(doc)
        denied = api.get(path, params=query)
        assert denied.status_code == 403 and denied.json()["code"] == "ACL_DENIED"
        assert "AX-" not in denied.text and "AX-" not in caplog.text
        _fails(ErrorCode.ACL_DENIED, service.consume, message)
        _fails(ErrorCode.ACL_DENIED, service.read, doc, vid)
    assert _counts(env) == (1, len(result.parents) + len(result.children), 1, 1)
