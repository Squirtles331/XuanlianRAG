"""WP-039 原件、解析和清洗修订的 PostgreSQL 集成验证。

每个测试使用新的签名主体和项目，真实完成扫描事件登记、隔离解析和清洗。
合成资料、分类回执和异常处置只用于测试，不生成企业批准或发布记录。
"""

import os
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, get_ident
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event, text
from sqlalchemy.exc import IntegrityError

from industrial_ai.bootstrap.app import create_app
from industrial_ai.bootstrap.knowledge import build_cleaner
from industrial_ai.bootstrap.settings import Settings
from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.knowledge.catalog.contracts import AddVersion, ShareSpace
from industrial_ai.knowledge.cleaning.contracts import ReviewCommand
from industrial_ai.platform.security.contracts import Action, DataLevel
from tests.contract.test_wp038_office import sample_xlsx
from tests.integration.test_wp019_registry import _RegistryFixture
from tests.integration.test_wp019_registry import fx as fx
from tests.integration.test_wp037_catalog import _command, _fails, _file
from tests.integration.test_wp037_catalog import env as env
from tests.integration.test_wp038_parser import _event, _parser, _ready, _upload

pytestmark = [pytest.mark.integration, pytest.mark.contract]

_TEXT = "  试验设备 AX-007 第三版 -0.50%  ".encode()
_CSV = '设备编号,运行时长\r\n"设备甲\n01",-0.50\r\n设备乙,\r\n设备乙,\r\n'.encode()


def _cleaner(env):
    """使用与原件目录相同的授权上下文装配清洗端口。

    不通过测试专有连接或直接写表注入成功状态。
    """
    who = env.identity
    return build_cleaner(who.engine, who.access, env.catalog)


def _parsed(env, ext="txt", data=_TEXT):
    """让指定合成输入经过完整上游管线。

    后续核验以这个不可变解析修订和精确文档版本为基准。
    """
    version = _ready(env, _upload(env, ext, data))
    return _parser(env).consume(_event(env, version))


def _parsed_event(env, parsed):
    """按租户、解析编号及事件种类定位真实投递。

    缺失或重复消息都应直接使测试失败。
    """
    with env.identity.engine.begin() as conn:
        return conn.execute(
            text("""
                SELECT e.event_id::uuid FROM outbox_event e
                JOIN outbox_delivery d ON d.tenant_id=e.tenant_id AND d.event_id=e.event_id
                WHERE e.tenant_id=:t AND e.aggregate_id=:p AND e.aggregate_type='parse_revision'
                  AND e.operation='knowledge.parsed' AND d.target='knowledge'
            """),
            dict(t=env.identity.tenant, p=parsed.parse_id),
        ).scalar_one()


def _counts(env):
    """分别核对清洗结果、投递事件、真实投递行和人工处置。

    新租户下的每笔重复副作用都应被统计到，防止只验证接口返回值。
    """
    with env.identity.engine.begin() as conn:
        return tuple(
            conn.execute(
                text("""
                    SELECT
                    (SELECT count(*) FROM clean_revision WHERE tenant_id=:t),
                    (SELECT count(*) FROM outbox_event
                     WHERE tenant_id=:t AND aggregate_type='clean_revision'),
                    (SELECT count(*) FROM outbox_delivery d JOIN outbox_event e
                     ON d.event_id=e.event_id AND d.tenant_id=e.tenant_id
                     WHERE e.tenant_id=:t AND e.aggregate_type='clean_revision'),
                    (SELECT count(*) FROM clean_review a JOIN clean_revision r
                     ON r.id=a.clean_id WHERE r.tenant_id=:t)
                """),
                dict(t=env.identity.tenant),
            ).one()
        )


def _client(env):
    """使用真实请求鉴权、路由和目录工厂构造 ASGI 客户端。

    临时凭据只通过授权头传入，租户和项目由受信入口解析。
    """
    who = env.identity
    app = create_app(
        Settings(environment="test", database_url=os.environ["INDUSTRIAL_TEST_PG_URL"]),
        agent_access=who.authenticate,
        catalog_factory=env.make,
    )
    return TestClient(app, headers={"Authorization": "Bearer " + who.jti})


def _review(ir, decision):
    """构造仅针对指定清洗修订的处置请求。

    不允许请求侧决定原文、处置人、权限或质量状态。
    """
    return dict(version_id=str(ir.version_id), clean_id=str(ir.clean_id), decision=decision)


def test_tc039_chain_keeps_parse_and_clean_revisions_separate(env):
    """扫描前、解析前和清洗前均不得返回空成功。

    验证原始空白仍存在于独立解析修订，清洗后设备型号、符号、百分比和位置未变。
    """
    cleaner = _cleaner(env)
    v = _upload(env, "txt", _TEXT)
    doc, vid = v.document_id, v.version_id
    _fails(ErrorCode.SCAN_REQUIRED, cleaner.clean, doc, vid)
    _ready(env, v)
    _fails(ErrorCode.NO_EVIDENCE, cleaner.clean, doc, vid)
    _fails(ErrorCode.ACL_DENIED, cleaner.consume, _event(env, v))
    parsed = _parser(env).parse(doc, vid)
    _fails(ErrorCode.NO_EVIDENCE, cleaner.read, doc, vid)
    assert _counts(env) == (0, 0, 0, 0)
    result = cleaner.consume(_parsed_event(env, parsed))
    assert (result.document_id, result.version_id, result.parse_id) == (doc, vid, parsed.parse_id)
    assert result.rule_version and result.clean_id != parsed.parse_id
    assert result == cleaner.clean(doc, vid) == cleaner.read(doc, vid)
    assert result.blocks[0].locator == parsed.blocks[0].locator
    assert result.blocks[0].text == _TEXT.decode().strip()
    assert result.restore() == parsed
    assert _parser(env).read(doc, vid).blocks[0].text == _TEXT.decode()
    assert _counts(env) == (1, 1, 1, 0)


@pytest.mark.security
@pytest.mark.parametrize(
    "kind,raw,expected",
    [
        ("txt", _TEXT, _TEXT.decode()),
        ("csv", "设备,净重\n其它资料,  -0.50 千克  \n".encode(), "  -0.50 千克  "),
    ],
)
def test_field_comparison_is_versioned_and_restricted(env, kind, raw, expected, caplog):
    """单条对照必须有独立复核权限，无法用日志编号或清洗编号切换原版。

    只有选定字段回传给有权主体。普通报告、错误响应和运行日志均不应出现原值。
    """
    parsed = _parsed(env, kind, raw)
    doc = parsed.document_id
    ir = _cleaner(env).clean(doc, parsed.version_id)
    base = f"/api/v1/documents/{doc}/cleaning"
    args = {"version_id": str(parsed.version_id), "clean_id": str(ir.clean_id)}
    with _client(env) as api:
        summary = api.get(base, params={"version_id": str(parsed.version_id)})
        assert summary.status_code == 200 and expected.strip() not in summary.text
        assert summary.json()["log_count"] == 1
        index = summary.json()["samples"][0]["index"]
        path = f"{base}/changes/{index}"
        sample = api.get(path, params=args)
        assert sample.status_code == 200 and sample.headers["cache-control"] == "no-store"
        fields = sample.json()
        assert fields["before"] == expected and fields["after"] == expected.strip()
        assert fields["locator"] == ir.changes[0].old_locator
        assert "其它资料" not in sample.text
        if kind == "csv":
            assert fields["cell"] == 4 and ["UNIT", "kg"] in fields["hints"]
        for bad in [0, index + 1]:
            assert api.get(f"{base}/changes/{bad}", params=args).json()["code"] == "NO_EVIDENCE"
        assert api.get(path, params={**args, "clean_id": str(uuid4())}).status_code == 409
        env.identity.remove(doc)
        env.identity.grant(doc, (Action.READ, Action.WRITE))
        denied = api.get(path, params=args)
        assert denied.status_code == 403 and expected.strip() not in denied.text
        assert expected.strip() not in caplog.text


@pytest.mark.security
def test_shared_reader_cannot_act_as_owner_or_replay_parsed_event(env):
    """两个主体对同一质量异常发起处置，显式共享仍只允许读。

    即使收件人具有完整的 M01 对象权限，也不能绕开目录所有权、事件主体及共享批准。
    """
    who = env.identity
    version = _ready(env, _upload(env, "csv", _CSV))
    doc, vid = version.document_id, version.version_id
    parsed = _parser(env).parse(doc, vid)
    event_id = _parsed_event(env, parsed)
    owner = _cleaner(env)
    ir = owner.consume(event_id)
    env.catalog.publish(doc, _command(version), uuid4().hex)
    reader = _RegistryFixture(who.engine)
    reader.tenant, reader.project = who.tenant, who.project
    for ref in (who.project, version.space_id, doc):
        reader.grant(ref)
    auth = reader.authenticate(who.engine, reader.jti, uuid4())
    other = build_cleaner(who.engine, auth, env.make(who.engine, auth))
    env.catalog.bind(
        version.space_id,
        ShareSpace(subject_id=reader.actor, active=True, expected_revision=1),
        uuid4().hex,
    )
    assert other.quality(doc, vid).status == "needs_review"
    _fails(ErrorCode.ACL_DENIED, other.consume, event_id)
    _fails(ErrorCode.ACL_DENIED, other.compare, doc, vid, ir.clean_id, 1)
    command = ReviewCommand.model_validate(_review(ir, "request_correction"))
    _fails(ErrorCode.ACL_DENIED, other.review, doc, command, uuid4().hex)
    assert owner.review(doc, command, uuid4().hex).status == "correction_required"
    assert other.quality(doc, vid).status == "correction_required"
    env.approval = None
    _fails(ErrorCode.ACL_DENIED, other.quality, doc, vid)


def test_conflicting_review_commands_are_serialized(env):
    """并行处理同一异常时，只能有一种处置及一条对应投递。

    已提交决定不可修改，幂等键不能复用于同一主体的另一清洗版本。
    """
    parsed = _parsed(env, "csv", _CSV)
    service = _cleaner(env)
    ir = service.clean(parsed.document_id, parsed.version_id)
    barrier = Barrier(2, timeout=10)

    def submit(decision):
        """并发提交互斥决定，用权威回执区分胜出和冲突。

        两个调用分别携带自己的幂等键。
        """
        data = ReviewCommand.model_validate(_review(ir, decision))
        key = uuid4().hex
        barrier.wait()
        try:
            return key, service.review(parsed.document_id, data, key)
        except DomainError as exc:
            assert exc.code == ErrorCode.VERSION_CONFLICT
            return key, None

    with ThreadPoolExecutor(2) as pool:
        outcomes = list(pool.map(submit, ("request_correction", "acknowledge")))
    [(key, report)] = [item for item in outcomes if item[1] is not None]
    assert report.status in ("acknowledged", "correction_required")
    assert service.quality(parsed.document_id, parsed.version_id) == report
    with env.identity.engine.begin() as conn:
        assert (
            conn.scalar(
                text("""
            SELECT count(*) FROM outbox_event WHERE tenant_id=:t AND aggregate_type='clean_review'
        """),
                dict(t=env.identity.tenant),
            )
            == 1
        )
    other = _parsed(env, "csv", _CSV)
    newer = service.clean(other.document_id, other.version_id)
    data = ReviewCommand.model_validate(_review(newer, "acknowledge"))
    _fails(ErrorCode.VERSION_CONFLICT, service.review, other.document_id, data, key)
    assert service.quality(other.document_id, other.version_id).status == "needs_review"
    assert _counts(env) == (2, 2, 2, 1)


@pytest.mark.parametrize("ext,data", [("csv", _CSV), ("xlsx", sample_xlsx())], ids=["csv", "xlsx"])
def test_m13_cells_cache_and_locations_survive_pg_roundtrip(env, ext, data):
    """核对跨行字段、负数、公式缓存、空格和合并跨度的实际数据库往返。

    消费者须能从清洗结果精确定位每个原始单元格，不能用零填充空白或缺失缓存。
    """
    parsed = _parsed(env, ext, data)
    cleaner = _cleaner(env)
    result = cleaner.consume(_parsed_event(env, parsed))
    assert result == cleaner.read(parsed.document_id, parsed.version_id)
    assert result.restore() == parsed
    for block, source in zip(result.blocks, parsed.blocks, strict=True):
        assert block.table_id == source.table_id and block.sheet == source.sheet
        for cell, old in zip(block.cells, source.cells, strict=True):
            assert cell.model_dump(exclude={"text"}) == old.model_dump(exclude={"text"})
            if not old.text:
                assert not cell.text
    if ext == "csv":
        cells = result.blocks[0].cells
        assert (cells[2].line, cells[2].end_line) == (2, 3)
        assert cells[2].text == "设备甲\n01" and cells[3].text == "-0.50"
        assert cells[-1].text == ""
    else:
        known, unknown = result.blocks[0].cells[-2:]
        assert known.cached == "119.50" and known.formula == "SUM(B3:C3)"
        assert unknown.cached is None and unknown.text == ""
    assert _parser(env).read(parsed.document_id, parsed.version_id) == parsed


def test_duplicate_delivery_is_atomic_and_immutable(env):
    """让两个工作线程同时消费同一真实解析事件。

    生产者只能写入一份修订和投递，已提交记录也不能用 SQL 原地覆盖。
    """
    parsed = _parsed(env)
    message = _parsed_event(env, parsed)
    barrier = Barrier(2, timeout=10)

    def run(_):
        """在不同工作线程创建独立服务。

        同步启动消费，使幂等保护必须跨越服务对象边界。
        """
        cleaner = _cleaner(env)
        barrier.wait()
        return cleaner.consume(message)

    with ThreadPoolExecutor(2) as pool:
        left, right = pool.map(run, range(2))
    assert left == right == _cleaner(env).consume(message)
    assert _counts(env) == (1, 1, 1, 0)
    with pytest.raises(IntegrityError), env.identity.engine.begin() as conn:
        conn.execute(
            text("UPDATE clean_revision SET clean_ir=clean_ir WHERE id=:id"),
            dict(id=left.clean_id),
        )
    assert _cleaner(env).read(parsed.document_id, parsed.version_id) == left


@pytest.mark.recovery
def test_late_cancellation_rolls_back_cleaning_and_delivery(env):
    """在清洗结果已写入的当前线程使租约失效。

    探针仅观察 SQL 操作类别，不保存原文参数。失败后应可重投且只生效一次。
    """
    parsed = _parsed(env)
    cleaner = _cleaner(env)
    owner = get_ident()
    inserted = False

    def observe(conn, cursor, statement, parameters, context, executemany):
        """确认本次事务实际尝试过写入。

        不依赖固定检查点调用次数推断落库时机。
        """
        nonlocal inserted
        if get_ident() == owner and "INSERT INTO CLEAN_REVISION" in statement.upper():
            inserted = True

    def fence():
        """只有写入发生之后才拒绝该工作租约。

        拒绝必须传播至外层数据库事务。
        """
        if inserted:
            raise DomainError(ErrorCode.STALE_FENCE, "清洗租约已失效")

    event.listen(env.identity.engine, "after_cursor_execute", observe)
    try:
        _fails(
            ErrorCode.STALE_FENCE,
            cleaner.clean,
            parsed.document_id,
            parsed.version_id,
            checkpoint=fence,
        )
    finally:
        event.remove(env.identity.engine, "after_cursor_execute", observe)
    assert inserted and _counts(env) == (0, 0, 0, 0)
    result = cleaner.consume(_parsed_event(env, parsed))
    _fails(
        ErrorCode.STALE_FENCE,
        cleaner.clean,
        parsed.document_id,
        parsed.version_id,
        checkpoint=fence,
    )
    assert cleaner.read(parsed.document_id, parsed.version_id) == result
    assert _counts(env) == (1, 1, 1, 0)


@pytest.mark.security
@pytest.mark.parametrize("same_tenant", [False, True], ids=["tenant", "project"])
def test_foreign_scope_cannot_use_event_or_revision(env, same_tenant):
    """即使已知原版、事件和清洗编号，也不能跨越租户或项目边界。

    同租户场景显式发放另一项目中的对象权限，防止仅因缺少 ACL 导致测试碰巧通过。
    """
    parsed = _parsed(env)
    message = _parsed_event(env, parsed)
    _cleaner(env).consume(message)
    who = env.identity
    other = _RegistryFixture(who.engine)
    if same_tenant:
        other.tenant, other.actor = who.tenant, who.actor
        other.grant(other.project)
    for ref in (parsed.space_id, parsed.document_id):
        other.grant(ref)
    access = other.authenticate(who.engine, other.jti, uuid4())
    denied = build_cleaner(who.engine, access, env.make(who.engine, access))
    _fails(ErrorCode.ACL_DENIED, denied.consume, message)
    for operation in (denied.clean, denied.read):
        _fails(ErrorCode.ACL_DENIED, operation, parsed.document_id, parsed.version_id)
    assert _counts(env) == (1, 1, 1, 0)


@pytest.mark.security
def test_revocation_and_prohibited_new_version_never_borrow_history(env):
    """新原件禁止读取时不可借用旧版清洗结果。

    旧版在仍有授权时可读，撤权后所有历史访问和重放必须被拒绝。
    """
    cleaner = _cleaner(env)
    v = _ready(env, env.upload())
    parsed = _parser(env).parse(v.document_id, v.version_id)
    message = _parsed_event(env, parsed)
    result = cleaner.consume(message)
    doc = v.document_id
    env.level = DataLevel.D4_PROHIBITED
    data = AddVersion(expected_revision=v.revision, **_file(b"restricted new version"))
    newer = _ready(env, env.catalog.add_version(doc, data, uuid4().hex))
    _fails(ErrorCode.DATA_RESTRICTED, cleaner.clean, doc, newer.version_id)
    assert cleaner.read(doc, v.version_id) == result
    env.identity.remove(doc)
    _fails(ErrorCode.ACL_DENIED, cleaner.consume, message)
    _fails(ErrorCode.ACL_DENIED, cleaner.read, doc, v.version_id)
    assert _counts(env) == (1, 1, 1, 0)


@pytest.mark.security
def test_acl_change_during_cleaning_commit_rolls_back_publication(env):
    """实际写入清洗修订期间，另一事务增加拒绝访问的策略版本。

    既有授权行的共享锁不能阻止新版本插入。即使原件和解析仍在，也必须阻止
    旧请求交付清洗结果、登记成功审计或创建下游消息。
    """
    who = env.identity
    parsed = _parsed(env)
    owner = get_ident()
    changed = False

    def revoke(conn, cursor, statement, parameters, context, executemany):
        """仅在清洗插入后执行一次独立的策略变更。

        该连接仍在处理原租约，外部策略提交与本次业务回滚相互独立。
        """
        nonlocal changed
        if changed or get_ident() != owner or "INSERT INTO CLEAN_REVISION" not in statement.upper():
            return
        changed = True
        with who.engine.begin() as other:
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
                    doc=parsed.document_id,
                    actor=who.actor,
                ),
            )

    event.listen(who.engine, "after_cursor_execute", revoke)
    try:
        _fails(ErrorCode.ACL_DENIED, _cleaner(env).clean, parsed.document_id, parsed.version_id)
    finally:
        event.remove(who.engine, "after_cursor_execute", revoke)
    assert changed and _counts(env) == (0, 0, 0, 0)
    _fails(ErrorCode.ACL_DENIED, _cleaner(env).consume, _parsed_event(env, parsed))


@pytest.mark.recovery
def test_missing_original_blocks_review_and_cached_access_until_recovered(env):
    """临时移走本例创建的唯一合成原件并在退出前恢复。

    访问清洗历史、消费缓存和提交处置都应要求原件真实可读，恢复后重投无需重复写入。
    """
    parsed = _parsed(env, "csv", _CSV)
    message = _parsed_event(env, parsed)
    cleaner = _cleaner(env)
    ir = cleaner.consume(message)
    (blob,) = env.root.rglob("*.blob")
    temporary = blob.with_suffix(".unavailable")
    blob.rename(temporary)
    try:
        _fails(ErrorCode.RECOVERY_REQUIRED, cleaner.consume, message)
        _fails(ErrorCode.RECOVERY_REQUIRED, cleaner.read, parsed.document_id, parsed.version_id)
        with _client(env) as api:
            res = api.post(
                f"/api/v1/documents/{parsed.document_id}/cleaning/review",
                json=_review(ir, "acknowledge"),
                headers={"Idempotency-Key": uuid4().hex},
            )
            assert res.status_code == 503 and res.json()["code"] == "RECOVERY_REQUIRED"
    finally:
        temporary.rename(blob)
    assert cleaner.consume(message) == ir and _counts(env) == (1, 1, 1, 0)


@pytest.mark.e2e
def test_clean_version_without_anomaly_rejects_review(env):
    """没有异常的原版不应产生人工处置记录。

    校验预览状态、授权头和身份不可伪造，确认接口没有额外触发清洗。
    """
    parsed = _parsed(env)
    path = f"/api/v1/documents/{parsed.document_id}/cleaning"
    params = {"version_id": str(parsed.version_id)}
    headers = {"Idempotency-Key": uuid4().hex}
    with _client(env) as api:
        assert api.get(path, params=params).json()["code"] == "NO_EVIDENCE"
        assert _counts(env) == (0, 0, 0, 0)
        ir = _cleaner(env).clean(parsed.document_id, parsed.version_id)
        response = api.get(path, params=params)
        assert response.status_code == 200
        quality = response.json()
        assert quality["status"] == "clean" and quality["issue_count"] == 0
        assert quality["changed_fields"] == 1 and quality["log_count"] == len(ir.changes)
        assert quality["samples"][0]["locator"] == parsed.blocks[0].locator
        assert quality["issues"] == []
        assert all(s not in response.text for s in ("AX-007", ir.changes[0].before_hash))
        body = _review(ir, "acknowledge")
        request = path + "/review"
        assert api.post(request, json=body).status_code == 400
        forged = {**body, "actor_id": str(uuid4())}
        assert api.post(request, json=forged, headers=headers).status_code == 422
        assert api.post(request, json=body, headers=headers).json()["code"] == "REVIEW_BLOCKED"
        assert _counts(env) == (1, 1, 1, 0)


@pytest.mark.security
def test_same_bytes_cannot_reuse_another_clean_revision_for_review(env):
    """相同字节的两份原件必须分别处理异常。

    当前主体对两份资料都有权限，编号不同仍不能把前一份决定绑定到后一份。
    """
    cleaner = _cleaner(env)
    original, copy = (_parsed(env, "csv", _CSV) for _ in range(2))
    assert original.source_digest == copy.source_digest and original.parse_id != copy.parse_id
    first = cleaner.clean(original.document_id, original.version_id)
    second = cleaner.clean(copy.document_id, copy.version_id)
    assert first.clean_id != second.clean_id
    path = f"/api/v1/documents/{copy.document_id}/cleaning"
    with _client(env) as api:
        wrong = {**_review(second, "acknowledge"), "clean_id": str(first.clean_id)}
        response = api.post(path + "/review", json=wrong, headers={"Idempotency-Key": uuid4().hex})
        assert response.status_code == 409 and response.json()["code"] == "VERSION_CONFLICT"
        assert _counts(env)[-1] == 0
        for ir in (first, second):
            report = api.get(
                f"/api/v1/documents/{ir.document_id}/cleaning",
                params={"version_id": str(ir.version_id)},
            )
            assert report.json()["status"] == "needs_review"


@pytest.mark.e2e
@pytest.mark.parametrize(
    "decision,status",
    [("acknowledge", "acknowledged"), ("request_correction", "correction_required")],
)
def test_quality_review_preserves_issues_and_rechecks_permission(env, decision, status):
    """人工处置必须有明确的审批动作权限，不能覆盖已提交的决定。

    用实际请求追踪号检查审计关联、脱敏与拒绝事件。新决定不得改写告警和原文。
    """
    who = env.identity
    parsed = _parsed(env, "csv", _CSV)
    doc, vid = parsed.document_id, parsed.version_id
    cleaner = _cleaner(env)
    ir = cleaner.consume(_parsed_event(env, parsed))
    path = f"/api/v1/documents/{doc}/cleaning"
    query = {"version_id": str(vid), "offset": 0, "limit": 20}
    request = path + "/review"
    body = _review(ir, decision)
    headers = {"Idempotency-Key": uuid4().hex}
    with _client(env) as api:
        assert api.get(path).status_code == 422
        assert api.get(path, params={**query, "offset": -1}).status_code == 422
        assert api.get(path, params={**query, "limit": 0}).status_code == 422
        report = api.get(path, params=query)
        assert report.status_code == 200 and report.headers["Cache-Control"] == "no-store"
        quality = report.json()
        assert quality["status"] == "needs_review"
        assert quality["clean_id"] == str(ir.clean_id)
        assert quality["parse_id"] == str(parsed.parse_id)
        assert quality["rule_version"] == ir.rule_version and quality["version_id"] == str(vid)
        assert 2 <= quality["issue_count"] == len(quality["issues"])
        assert all(s not in report.text for s in ("设备甲", "-0.50", parsed.source_digest))
        for offset, issue in enumerate(quality["issues"]):
            page = api.get(path, params={**query, "offset": offset, "limit": 1}).json()
            assert page["issues"] == [issue] and page["issue_count"] == quality["issue_count"]
            expected = offset + 1 if offset + 1 < quality["issue_count"] else None
            assert page["next_offset"] == expected
        # 保留读写权限以验证 APPROVE 是独立条件，不能因持有管理员角色而短路。
        who.remove(doc)
        who.grant(doc, (Action.READ, Action.WRITE))
        assert api.get(path, params=query).status_code == 200
        denied = api.post(request, json=body, headers=headers)
        assert denied.status_code == 403 and _counts(env)[-1] == 0
        who.remove(doc)
        who.grant(doc)
        posted = api.post(request, json=body, headers=headers)
        assert posted.status_code == 200
        reviewed = posted.json()
        assert reviewed["status"] == status and reviewed["issues"] == quality["issues"]
        assert api.get(path, params=query).json()["status"] == status
        assert api.post(request, json=body, headers=headers).json() == reviewed
        other = "acknowledge" if decision == "request_correction" else "request_correction"
        for key in (headers, {"Idempotency-Key": uuid4().hex}):
            conflict = api.post(request, json=_review(ir, other), headers=key)
            assert conflict.status_code == 409 and conflict.json()["code"] == "VERSION_CONFLICT"
        assert cleaner.read(doc, vid) == ir and _parser(env).read(doc, vid) == parsed
        assert _counts(env)[-1] == 1
        with pytest.raises(IntegrityError), who.engine.begin() as conn:
            conn.execute(
                text("UPDATE clean_review SET clean_id=clean_id WHERE clean_id=:c"),
                dict(c=ir.clean_id),
            )
        with who.engine.begin() as conn:
            for response, allowed in ((posted, True), (denied, False)):
                rows = conn.execute(
                    text("""
                        SELECT allowed,reason,details FROM audit_event
                        WHERE tenant_id=:t AND actor_id=:a AND trace_id=:trace
                    """),
                    dict(t=who.tenant, a=who.actor, trace=UUID(response.headers["X-Trace-Id"])),
                ).all()
                assert any(row.allowed is allowed for row in rows)
                assert all(
                    s not in str(rows) for s in ("设备甲", "-0.50", headers["Idempotency-Key"])
                )
        who.remove(doc)
        assert api.post(request, json=body, headers=headers).status_code == 403
        assert api.get(path, params=query).status_code == 403
        assert _counts(env)[-1] == 1
