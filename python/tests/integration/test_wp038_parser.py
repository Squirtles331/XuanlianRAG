"""WP-038 原件到解析修订的实际整链路测试。

真实 PostgreSQL、私有文件、隔离进程和 API。扫描和审批回执使用 WP-037
受控合同夹具，不读取真实客户资料或调用任何外部服务。
"""

import base64
import hashlib
import os
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from industrial_ai.bootstrap.app import create_app
from industrial_ai.bootstrap.knowledge import build_parser
from industrial_ai.bootstrap.settings import Settings
from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.knowledge.catalog.contracts import AddVersion, Upload
from industrial_ai.knowledge.catalog.scanning import _TYPES
from industrial_ai.knowledge.parser.contracts import DocumentIR
from industrial_ai.platform.security.contracts import DataLevel
from tests.contract.test_wp038_office import sample_docx, sample_xlsx
from tests.contract.test_wp038_pdf import _SCAN, _document, sample_pdf
from tests.integration.test_wp019_registry import _RegistryFixture
from tests.integration.test_wp019_registry import fx as fx
from tests.integration.test_wp037_catalog import _command, _fails
from tests.integration.test_wp037_catalog import env as env

pytestmark = [pytest.mark.integration, pytest.mark.contract]


def _upload(env, ext, raw):
    """通过目录真实隔离上传并单独发放文档授权。

    同名资料每次使用独立来源，避免把摘要误作读取凭据。
    """
    data = Upload(
        space_id=env.create().space_id,
        filename="样本." + ext,
        media_type=_TYPES[ext],
        content_base64=base64.b64encode(raw).decode(),
        source_ref=uuid4(),
    )
    v = env.catalog.upload(data, uuid4().hex)
    env.identity.grant(v.document_id)
    return v


def _ready(env, v):
    """由测试用可信端口回执解除隔离。

    返回精确版本，不能从当前文档推断最近处理的版本。
    """
    return env.catalog.process(v.document_id, _command(v), uuid4().hex)


def _parser(env):
    """把当前测试主体与实际目录装配到解析入口。

    不直接向解析结果表注入成功数据。
    """
    who = env.identity
    return build_parser(who.engine, who.access, env.catalog)


def _counts(env):
    """核对当前租户已登记的解析记录与投影消息数量。

    只统计本用例创建的独立租户与解析事件。
    """
    with env.identity.engine.begin() as conn:
        return tuple(
            conn.execute(
                text("""
            SELECT (SELECT count(*) FROM parse_revision WHERE tenant_id=:t),
                  (SELECT count(*) FROM outbox_event WHERE tenant_id=:t
                   AND operation='knowledge.parsed')
        """),
                {"t": env.identity.tenant},
            ).one()
        )


def _event(env, version):
    """从真实 outbox 取出指定原版的扫描事件。

    事件必须同时有对应的命令、主体和独立投递行。
    """
    with env.identity.engine.begin() as conn:
        return conn.execute(
            text("""
           SELECT c.id FROM knowledge_command c JOIN outbox_event e
              ON c.tenant_id=e.tenant_id AND c.id::text=e.event_id
           JOIN outbox_delivery d ON d.event_id=e.event_id AND e.tenant_id=d.tenant_id
           WHERE c.tenant_id=:t AND c.version_id=:v AND c.operation='knowledge.ready'
           AND d.target='knowledge'
        """),
            {"t": env.identity.tenant, "v": version.version_id},
        ).scalar_one()


@pytest.mark.parametrize(
    ("ext", "data"),
    [
        ("pdf", sample_pdf()),
        ("docx", sample_docx()),
        ("xlsx", sample_xlsx()),
        ("csv", '\ufeff编号;金额\r\n"一\n号";-3.00\r\n'.encode()),
        ("md", "# 计划\n## 产量\n按月核对\n".encode()),
        ("txt", "第一章 概况\n\n产能 1.50 万件\n".encode()),
    ],
    ids=["pdf", "docx", "xlsx", "csv", "md", "txt"],
)
def test_tc038_six_formats_from_scanned_event_to_ir(env, ext, data):
    """六种真实文件经过扫描事件和隔离解析，落库后重放结果一致。

    逐一核对中文数字样本、原始位置、表头和公式缓存，不用字符数量替代正确性。
    """
    version = _upload(env, ext, data)
    parser = _parser(env)
    doc, vid = version.document_id, version.version_id
    _fails(ErrorCode.SCAN_REQUIRED, parser.parse, doc, vid)
    _ready(env, version)
    _fails(ErrorCode.NO_EVIDENCE, parser.read, doc, vid)
    event = _event(env, version)
    ir = parser.consume(event)
    assert ir == parser.consume(event) == parser.read(doc, vid)
    assert DocumentIR.model_validate_json(ir.model_dump_json()) == ir
    assert ir.tenant_id == env.identity.tenant and ir.project_id == env.identity.project
    assert (ir.document_id, ir.version_id, ir.space_id, ir.source_ref) == (
        doc,
        vid,
        version.space_id,
        version.source_ref,
    )
    assert ir.format == ext and ir.source_digest == hashlib.sha256(data).hexdigest()
    assert ir.classification == "D2_internal" and ir.blocks
    quality = parser.quality(doc, vid)
    assert quality.samples[0].order == 1 and quality.samples[-1].order == len(ir.blocks)
    assert _counts(env) == (1, 1)
    if ext == "pdf":
        assert [b.text for b in ir.blocks[:4]] == ["左栏上", "左栏下", "右栏上", "右栏下"]
        assert quality.tables == 1 and quality.pages == 2
        assert ir.blocks[0].bbox == (40, 68, 76, 80)
        assert ir.blocks[-1].cells[-1].header_ref == ir.blocks[-2].cells[1].locator
        assert ir.blocks[-1].page == 2 and ir.blocks[-1].cells[-1].text == "0.00"
    elif ext == "docx":
        assert quality.tables == 2 and ir.blocks[2].kind == "list"
        assert len(ir.blocks[2].headings) == 2
        assert any(c.row_span == 2 for c in ir.blocks[3].cells)
    elif ext == "xlsx":
        assert [b.sheet for b in ir.blocks] == ["产量", "备注"]
        cached, missing = ir.blocks[0].cells[-2:]
        assert cached.cached == "119.50" and cached.formula == "SUM(B3:C3)"
        assert missing.cached is None and missing.text == "" and missing.locator.endswith("#C4")
        assert "FORMULA_CACHE_MISSING" in {w.code for w in ir.warnings}
    elif ext == "csv":
        assert ir.encoding == "utf-8-sig" and ir.delimiter == ";"
        cells = ir.blocks[0].cells
        assert cells[-1].text == "-3.00" and cells[-2].text == "一\n号"
        assert (cells[-2].line, cells[-2].end_line) == (2, 3)
    elif ext == "md":
        assert ir.blocks[-1].headings == ("计划", "产量") and ir.blocks[-1].line == 3
    else:
        assert ir.blocks[-1].line == 3 and ir.blocks[-1].text == "产能 1.50 万件"


@pytest.mark.security
@pytest.mark.parametrize(
    ("data", "code"),
    [
        (_document(_SCAN), ErrorCode.DOC_UNSUPPORTED),
        (b"%PDF-1.7\nprivate /Type /Page\n%%EOF", ErrorCode.DOC_CORRUPT),
        (_document(b"", b"").replace(b"/Count 2", b"/Count 1"), ErrorCode.DOC_CORRUPT),
    ],
    ids=["scan", "corrupt", "count"],
)
def test_tc038_parse_failures_never_create_results(env, data, code):
    """扫描件、损坏结构和不一致页树不产生空成功，错误只留安全分类及版本引用。

    原文和底层解析异常不得出现在 PG 审计中。
    """
    v = _ready(env, _upload(env, "pdf", data))
    _fails(code, _parser(env).parse, v.document_id, v.version_id)
    assert _counts(env) == (0, 0)
    with env.identity.engine.begin() as conn:
        row = conn.execute(
            text("""
            SELECT reason,details FROM audit_event WHERE tenant_id=:t AND action='parse.extract'
            AND NOT allowed AND object_ref=:ref
        """),
            {"t": env.identity.tenant, "ref": str(v.version_id)},
        ).one()
        assert row.reason == code.value and "private" not in str(row.details)


@pytest.mark.security
@pytest.mark.parametrize(
    ("data", "code"),
    [
        (sample_pdf().replace(b"/Root", b"/Encrypt 9 0 R /Root"), ErrorCode.DOC_UNSUPPORTED),
        (_document(*([b""] * 257)), ErrorCode.DOC_LIMIT),
    ],
    ids=["encrypted", "pages"],
)
def test_tc038_reject_unsafe_before_queue(env, data, code):
    """前置隔离拒绝加密及超页数文件。

    不得留下已登记原件、解析引用或解析消息。
    """
    _fails(code, _upload, env, "pdf", data)
    assert not list(env.root.rglob("*.blob")) and _counts(env) == (0, 0)


@pytest.mark.security
def test_tc038_revocation_during_processing_and_delivery(env):
    """解析准备完成后由第二事务撤销，计算完成时必须再次检查权限。

    验证目录未持锁跨越解析阶段，晚到结果不会复活旧版。
    """
    v = _ready(env, env.upload())
    parser = _parser(env)
    event = _event(env, v)
    calls = 0

    def checkpoint():
        """在原件快照取出后提交撤销，随后允许工作进程继续。

        用真实数据库变更验证双重访问边界。
        """
        nonlocal calls
        calls += 1
        if calls == 2:
            env.catalog.revoke(v.document_id, _command(v), "withdraw")

    _fails(ErrorCode.ACL_DENIED, parser.consume, event, checkpoint=checkpoint)
    assert calls >= 2 and _counts(env) == (0, 0)
    _fails(ErrorCode.ACL_DENIED, parser.consume, event)
    _fails(ErrorCode.ACL_DENIED, parser.consume, uuid4())


def test_concurrent_redelivery_immutable_parse_and_no_duplicate_events(env):
    """令两个线程同时完成输入读取，独立解析后竞争同一个唯一键。

    两边应返回相同编号，主库和投递都只生效一次，禁止覆盖已提交结果。
    """
    v = _ready(env, env.upload())
    barrier = Barrier(2, timeout=10)
    event = _event(env, v)

    def run(_):
        """在准备快照之后同步两个线程，分别执行实际解析。

        不依赖调度时序碰巧出现并发。
        """
        count = 0

        def check():
            """只在第一次进入隔离服务时等待另一方。

            后续取消检查不能再次阻塞。
            """
            nonlocal count
            count += 1
            if count == 2:
                barrier.wait()

        return _parser(env).consume(event, checkpoint=check)

    with ThreadPoolExecutor(2) as pool:
        left, right = pool.map(run, range(2))
    assert left == right and _counts(env) == (1, 1)
    with pytest.raises(IntegrityError), env.identity.engine.begin() as conn:
        conn.execute(
            text("UPDATE parse_revision SET result_digest=repeat('0',64) WHERE id=:id"),
            {"id": left.parse_id},
        )
    assert _parser(env).read(v.document_id, v.version_id) == left


@pytest.mark.security
def test_tenant_missing_object_and_revocation_block_historical_access(env):
    """即使已保存完整解析，跨租户、撤权及原件缺失也不允许访问。

    结果不能独立于原件继续提供下载或质检。
    """
    v = _ready(env, env.upload())
    parser = _parser(env)
    doc, vid = v.document_id, v.version_id
    parser.parse(doc, vid)
    other = _RegistryFixture(env.identity.engine)
    second = build_parser(other.engine, other.access, env.make(other.engine, other.access))
    _fails(ErrorCode.ACL_DENIED, second.read, doc, vid)
    _fails(ErrorCode.ACL_DENIED, second.consume, _event(env, v))
    env.identity.remove(doc)
    _fails(ErrorCode.ACL_DENIED, parser.parse, doc, vid)
    env.identity.grant(doc)
    next(env.root.rglob("*.blob")).unlink()
    _fails(ErrorCode.RECOVERY_REQUIRED, parser.quality, doc, vid)
    assert _counts(env) == (1, 1)


@pytest.mark.security
def test_forbidden_classification_and_new_version_failure(env):
    """禁止下载的原件不能交给解析器，失败的新版本也不污染旧版结果。

    代理身份持有管理员角色仍不得绕过分类策略。
    """
    parser = _parser(env)
    v = _ready(env, env.upload())
    first = parser.parse(v.document_id, v.version_id)
    env.level = DataLevel.D4_PROHIBITED
    newer = env.catalog.add_version(
        v.document_id,
        AddVersion(
            expected_revision=v.revision,
            filename="v2.txt",
            media_type="text/plain",
            source_ref=uuid4(),
            content_base64=base64.b64encode(b"never deliver").decode(),
        ),
        "new",
    )
    _ready(env, newer)
    _fails(ErrorCode.DATA_RESTRICTED, parser.parse, newer.document_id, newer.version_id)
    assert parser.read(v.document_id, v.version_id) == first
    assert _counts(env) == (1, 1)


@pytest.mark.e2e
def test_quality_endpoint_checks_live_acl_and_omits_body(env):
    """实际质量入口只返回当前有权访问的定位和警告，禁止暴露正文或哈希。

    未指定原版、尚无解析以及删除后的状态分别验证。
    """
    who = env.identity
    v = _ready(env, _upload(env, "xlsx", sample_xlsx()))
    path = f"/api/v1/documents/{v.document_id}/quality"
    params = {"version_id": str(v.version_id)}
    app = create_app(
        Settings(environment="test", database_url=os.environ["INDUSTRIAL_TEST_PG_URL"]),
        agent_access=who.authenticate,
        catalog_factory=env.make,
    )
    with TestClient(app, headers={"Authorization": "Bearer " + who.jti}) as client:
        assert client.get(path).status_code == 422
        assert client.get(path, params=params).json()["code"] == "NO_EVIDENCE"
        ir = _parser(env).consume(_event(env, v))
        response = client.get(path, params=params)
        assert response.status_code == 200 and response.headers["Cache-Control"] == "no-store"
        assert response.json()["parse_id"] == str(ir.parse_id)
        assert response.json()["status"] == "needs_review"
        assert response.json()["tables"] == 2 and response.json()["cells"] == 8
        assert all(s not in response.text for s in ("119.50", "已复核", "SUM(", ir.source_digest))
        env.catalog.delete(v.document_id, _command(v), "delete")
        assert client.get(path, params=params).status_code == 403


def test_late_fence_failure_rolls_back_both_records(env):
    """任务在实际插入后失去租约，文档及投影必须一起回滚。

    监听本连接实际执行的 SQL 语句，避免用固定次数猜测数据库写入时机。
    """
    from sqlalchemy import event

    v = _ready(env, env.upload())
    parser = _parser(env)
    seen = False

    def observe(conn, cursor, statement, parameters, context, executemany):
        """标记目标语句已经执行，不读取或保存 SQL 参数。

        在真实事务中复现写入后取消。
        """
        nonlocal seen
        if "INSERT INTO parse_revision" in statement:
            seen = True

    def fence():
        """写入前仍获允许运行，写入后发生栅栏变化。

        任务引擎拒绝结果后必须由外层事务回滚。
        """
        if seen:
            raise DomainError(ErrorCode.STALE_FENCE, "租约已过期")

    event.listen(env.identity.engine, "after_cursor_execute", observe)
    try:
        _fails(ErrorCode.STALE_FENCE, parser.parse, v.document_id, v.version_id, checkpoint=fence)
    finally:
        event.remove(env.identity.engine, "after_cursor_execute", observe)
    assert seen and _counts(env) == (0, 0)
    parser.parse(v.document_id, v.version_id)
    assert _counts(env) == (1, 1)


def test_stale_checkpoint_cannot_replay_cached_result(env):
    """已有记录时仍须执行交付前的任务校验。

    二次提交不许因缓存命中忽略刚发生的取消。
    """
    v = _ready(env, env.upload())
    parser = _parser(env)
    parser.parse(v.document_id, v.version_id)
    calls = 0

    def fence():
        """第二次检查拒绝。

        已提交的合法记录不受影响。
        """
        nonlocal calls
        calls += 1
        if calls > 1:
            raise DomainError(ErrorCode.STALE_FENCE, "租约已过期")

    _fails(ErrorCode.STALE_FENCE, parser.parse, v.document_id, v.version_id, checkpoint=fence)
    assert _counts(env) == (1, 1)


@pytest.mark.security
def test_approval_revoked_while_reading_result(env):
    """索引授权在读取解析记录的事务内失效。

    第二次检查必须发现变化，阻断历史结果交付。
    """
    from datetime import timedelta

    from industrial_ai.knowledge.catalog.service import Catalog

    v = env.publish()
    _parser(env).parse(v.document_id, v.version_id)
    who = env.identity
    calls = 0

    def verify(conn, original, level):
        """同一原版的批准在首次核验后撤回。

        只改变合成协议结果，实库记录保持不动。
        """
        nonlocal calls
        calls += 1
        proof = env.verify(conn, original, level)
        return proof.model_copy(update={"approved": calls == 1})

    catalog = Catalog(
        who.engine, who.access, env.blobs, retention=timedelta(days=1), verify_generation=verify
    )
    parser = build_parser(who.engine, who.access, catalog)
    _fails(ErrorCode.APPROVAL_REQUIRED, parser.read, v.document_id, v.version_id)
    assert calls == 2
