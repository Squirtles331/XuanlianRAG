"""WP-037 实库、私有文件、授权和 HTTP 闭环。

临时租户在真实 M01 上验签，安全扫描器和索引批准只演练受控端口合同。
不向生产发放权限，不声明企业扫描、审批或真实向量索引已经完成。
"""

import base64
import hashlib
import io
import os
import zipfile
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from industrial_ai.bootstrap.app import create_app
from industrial_ai.bootstrap.settings import Settings
from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.knowledge.catalog.blobs import PrivateBlobs
from industrial_ai.knowledge.catalog.contracts import (
    AddVersion,
    CreateSpace,
    GenerationRef,
    ReindexCommand,
    ScanReceipt,
    ScopeKind,
    ShareSpace,
    State,
    Upload,
    VersionCommand,
)
from industrial_ai.knowledge.catalog.service import Catalog, collect_orphans
from industrial_ai.platform.security.contracts import Action, DataLevel
from industrial_ai.runtime.agent_registry.contracts import RetireAgent
from tests.integration.test_wp019_registry import _RegistryFixture
from tests.integration.test_wp019_registry import fx as fx

pytestmark = [pytest.mark.integration, pytest.mark.contract]

CONTENT = "隔离演练样本 WP037".encode()


def _file(raw=CONTENT):
    """生成独立的虚构来源引用。

    不引用客户文件，也不传递任何身份或审批字段。
    """
    return dict(
        filename="测试文件.txt",
        media_type="text/plain",
        source_ref=uuid4(),
        content_base64=base64.b64encode(raw).decode(),
    )


def _command(version):
    """从服务端回执构造带并发条件的定位。

    客户端无法声明版本状态或密级。
    """
    return VersionCommand(version_id=version.version_id, expected_revision=version.revision)


def _fails(code, fn, *args, **kwargs):
    """逐项核对拒绝原因。

    拒绝异常不得泄漏文件名或正文。
    """
    with pytest.raises(DomainError) as failure:
        fn(*args, **kwargs)
    assert failure.value.code == code
    assert "测试文件" not in str(failure.value) and "隔离演练样本" not in str(failure.value)


class _Environment:
    """构造独立的合成安全回执及资料目录。

    通过替换待核验的精确字段演练不一致情形。权限、审计、存储和投递均为实物。
    """

    def __init__(self, identity, root):
        """每次测试重新建立独立的租户、项目及存储。

        未配置索引绑定时默认没有代际，避免空结果发布。
        """
        self.identity = identity
        self.root = root
        self.blobs = PrivateBlobs(root)
        self.generation = {}
        self.approval = uuid4()
        self.level = DataLevel.D2_INTERNAL
        self.clean = True
        self.calls = 0
        self.catalog = self.make(identity.engine, identity.access)

    def make(self, engine, access):
        """按当前身份重新装配端口，检索审批引用不跨请求缓存。

        共享批准为独立合成引用，不授予实际项目权限。
        """
        return Catalog(
            engine,
            access,
            self.blobs,
            retention=timedelta(days=1),
            scanner=self.scan,
            verify_generation=self.verify,
            share_check=lambda *_: self.approval,
            agent_version=self.identity.service.active_version,
        )

    def scan(self, original, data):
        """使用真实文件摘要绑定本地测试回执。

        仅用于合同验证，不检查企业恶意样本或调用外部服务。
        """
        self.calls += 1
        assert hashlib.sha256(data).hexdigest() == original.digest
        self.generation[original.version_id] = GenerationRef(
            original=original,
            classification=self.level,
            generation_id=uuid4(),
            approval_id=uuid4(),
            built=True,
            verified=True,
            approved=True,
        )
        return ScanReceipt(
            original=original, receipt_id=uuid4(), classification=self.level, clean=self.clean
        )

    def verify(self, conn, original, level):
        """模拟已经在受控索引端登记的指定代际。

        访问时必须处于同一权威事务中并传递正确密级。
        """
        assert conn.in_transaction() and isinstance(level, DataLevel)
        return self.generation.get(original.version_id)

    def create(self, kind="project"):
        """登记空间并经独立权限管理步骤显式分配权限。

        只有智能体空间需要单独绑定对应资源。
        """
        agent = self.identity.agent("knowledge_agent") if kind == "agent" else None
        data = CreateSpace(kind=kind, name="同名空间", agent_id=agent)
        space = self.catalog.create(data, uuid4().hex)
        self.identity.grant(space.space_id)
        return space

    def upload(self, space=None):
        """登记并单独发放文档访问权。

        新命令一律使用新键，确保不会跨主体误用历史结果。
        """
        space = space or self.create()
        version = self.catalog.upload(Upload(space_id=space.space_id, **_file()), uuid4().hex)
        self.identity.grant(version.document_id)
        return version

    def publish(self, space=None):
        """按精确版本扫描后通过合成索引及审批协议。

        不产生实际发布或外部请求。
        """
        v = self.upload(space)
        ready = self.catalog.process(v.document_id, _command(v), "scan")
        return self.catalog.publish(v.document_id, _command(ready), "publish")


@pytest.fixture
def env(fx, tmp_path):
    """使用隔离 PostgreSQL 租户及临时文件目录。

    数据库访问凭据仅由测试环境变量提供。
    """
    return _Environment(fx, tmp_path / "owned")


@pytest.mark.parametrize("kind", list(ScopeKind))
def test_space_scopes_and_project_binding(env, kind):
    """M11-FUNC 各用途都必须显式绑定当前项目，即使公共库也需授权。

    智能体资源撤权和项目撤权分别验证。
    """
    who, c = env.identity, env.catalog
    space = env.create(kind)
    assert space.owner_id == who.actor and space.project_id == who.project
    assert c.list_spaces().items == [space]
    if space.agent_id:
        who.remove(space.agent_id)
        assert c.list_spaces().items == []
    who.remove(who.project)
    _fails(ErrorCode.ACL_DENIED, c.list_spaces)


def test_space_pagination_create_replay_and_no_self_grants(env):
    """空间分页只计已授权数据，禁止借助重放或共享自授权。

    旧请求签名不变，撤权后的响应仍需重新过滤。
    """
    who, c = env.identity, env.catalog
    data = CreateSpace(name="空间", kind="personal")
    space = c.create(data, "create")
    assert c.list_spaces().items == []
    _fails(ErrorCode.ACL_DENIED, c.create, data, "create")
    who.grant(space.space_id)
    assert c.create(data, "create") == space
    other = env.create()
    first = c.list_spaces(limit=1)
    second = c.list_spaces(first.next_cursor, limit=1)
    assert first.next_cursor == first.items[0].space_id and second.next_cursor is None
    assert {i.space_id for i in first.items + second.items} == {space.space_id, other.space_id}
    _fails(ErrorCode.MODEL_SCHEMA_INVALID, c.list_spaces, None, 101)
    _fails(
        ErrorCode.ACL_DENIED,
        c.bind,
        space.space_id,
        ShareSpace(subject_id=who.actor, active=True, expected_revision=1),
        "self",
    )


@pytest.mark.security
def test_tc037_quarantine_missing_and_wrong_receipts(env):
    """未扫描禁读，扫描器缺失、错版、超时或不安全均不释放原件。

    原幂等键可重试，已成功的扫描不会因重试而重复执行。
    """
    who, c = env.identity, env.catalog
    v = env.upload()
    doc, vid = v.document_id, v.version_id
    assert v.state == State.QUARANTINED and v.classification is None
    _fails(ErrorCode.SCAN_REQUIRED, c.read, doc, vid)
    _fails(ErrorCode.SCAN_REQUIRED, c.publish, doc, _command(v), "pub")
    standalone = Catalog(who.engine, who.access, env.blobs, retention=timedelta(days=1))
    _fails(ErrorCode.SCAN_REQUIRED, standalone.process, doc, _command(v), "scan")
    env.clean = False
    _fails(ErrorCode.SCAN_REQUIRED, c.process, doc, _command(v), "scan")
    env.clean = True

    def wrong(original, data):
        """故意使用另一租户标识但相同摘要。

        不能只比对文件摘要。
        """
        return env.scan(original.model_copy(update={"tenant_id": uuid4()}), data)

    def timeout(*_):
        """演练端口报告扫描超时。

        不得依靠旧回执或信任上传的数据。
        """
        raise TimeoutError

    for scanner, code in [
        (wrong, ErrorCode.SCAN_REQUIRED),
        (timeout, ErrorCode.DEPENDENCY_UNAVAILABLE),
    ]:
        isolated = Catalog(
            who.engine, who.access, env.blobs, retention=timedelta(days=1), scanner=scanner
        )
        _fails(code, isolated.process, doc, _command(v), "scan")
        assert c.describe(doc, vid) == v
    ready = c.process(doc, _command(v), "scan")
    assert c.process(doc, _command(v), "scan") == ready and env.calls == 3
    assert c.read(doc, vid) == CONTENT and ready.state == State.READY
    _fails(ErrorCode.ACL_DENIED, c.read, doc, vid, generation_id=uuid4())
    _fails(ErrorCode.INDEX_NOT_READY, standalone.publish, doc, _command(ready), "pub")


@pytest.mark.security
def test_index_generation_is_verified_and_live(env):
    """发布核对索引、批准、密级、原版，引用命中后仍实时复验。

    故意保留过时索引记录，确认撤销后不再返回原文。
    """
    c = env.catalog
    v = env.upload()
    doc, vid = v.document_id, v.version_id
    ready = c.process(doc, _command(v), "scan")
    good = env.generation[vid]
    for changed in (
        {"built": False},
        {"verified": False},
        {"approved": False},
        {"classification": DataLevel.D1_PUBLIC},
        {"original": good.original.model_copy(update={"version_id": uuid4()})},
    ):
        env.generation[vid] = good.model_copy(update=changed)
        _fails(
            ErrorCode.APPROVAL_REQUIRED if "approved" in changed else ErrorCode.INDEX_NOT_READY,
            c.publish,
            doc,
            _command(ready),
            "pub",
        )
        assert c.describe(doc, vid) == ready
    env.generation[vid] = good
    pub = c.publish(doc, _command(ready), "pub")
    assert pub.generation_id == good.generation_id and pub.state == State.PUBLISHED
    assert c.publish(doc, _command(ready), "pub") == pub
    assert c.read(doc, vid, generation_id=pub.generation_id) == CONTENT
    env.generation[vid] = good.model_copy(update={"approval_id": uuid4()})
    _fails(ErrorCode.APPROVAL_REQUIRED, c.read, doc, vid)
    env.generation[vid] = good.model_copy(update={"generation_id": uuid4()})
    _fails(ErrorCode.INDEX_NOT_READY, c.read, doc, vid)
    env.generation[vid] = good
    revoked = c.revoke(doc, _command(pub), "rev")
    assert revoked.state == State.REVOKED and c.revoke(doc, _command(pub), "rev") == revoked
    _fails(ErrorCode.ACL_DENIED, c.read, doc, vid, generation_id=pub.generation_id)
    _fails(ErrorCode.VERSION_CONFLICT, c.publish, doc, _command(ready), "pub")
    _fails(ErrorCode.REVOKED, c.revoke, doc, _command(revoked), "rev2")


@pytest.mark.security
def test_private_knowledge_share_approval_acl_and_unbind(env):
    """即使有 M01 的资源读权，未挂接的主体仍不可见。

    撤回审批、删除 ACL 和显式解除绑定三条路径都必须即时生效。
    """
    who, c = env.identity, env.catalog
    space = env.create("personal")
    pub = env.publish(space)
    reader = _RegistryFixture(who.engine)
    reader.tenant, reader.project = who.tenant, who.project
    other = env.make(who.engine, reader.authenticate(who.engine, reader.jti, uuid4()))
    for ref in (who.project, space.space_id, pub.document_id):
        reader.grant(ref, [Action.READ])
    assert other.list_spaces().items == []
    _fails(ErrorCode.ACL_DENIED, other.read, pub.document_id, pub.version_id)
    bind = ShareSpace(subject_id=reader.actor, active=True, expected_revision=1)
    backup = env.approval
    env.approval = None
    _fails(ErrorCode.ACL_DENIED, c.bind, space.space_id, bind, "share")
    env.approval = backup
    result = c.bind(space.space_id, bind, "share")
    assert c.bind(space.space_id, bind, "share") == result
    assert other.list_spaces().items[0].revision == 2
    assert other.read(pub.document_id, pub.version_id) == CONTENT
    env.approval = uuid4()
    _fails(ErrorCode.ACL_DENIED, other.read, pub.document_id, pub.version_id)
    env.approval = backup
    who.remove(pub.document_id)
    _fails(ErrorCode.ACL_DENIED, other.read, pub.document_id, pub.version_id)
    who.grant(pub.document_id)
    reader.grant(pub.document_id, [Action.READ])
    assert other.read(pub.document_id, pub.version_id) == CONTENT
    unbind = ShareSpace(subject_id=reader.actor, active=False, expected_revision=2)
    assert not c.bind(space.space_id, unbind, "unshare").active
    _fails(ErrorCode.VERSION_CONFLICT, c.bind, space.space_id, bind, "share")
    _fails(ErrorCode.ACL_DENIED, other.read, pub.document_id, pub.version_id)


@pytest.mark.security
def test_tc037_cross_tenant_same_filename_and_missing_bytes(env):
    """相同文件进入两个租户得到不同对象，丢失原件时只影响所属租户。

    不得泄漏去重结果，也不能因文件相同从另一租户取回。
    """
    who, c = env.identity, env.catalog
    first = env.publish()
    other = _Environment(_RegistryFixture(who.engine), env.root)
    second = other.publish()
    assert first.filename == second.filename and first.document_id != second.document_id
    assert "digest" not in first.model_dump() and "blob_id" not in first.model_dump()
    _fails(ErrorCode.ACL_DENIED, c.read, second.document_id, second.version_id)
    _fails(ErrorCode.ACL_DENIED, other.catalog.read, first.document_id, first.version_id)
    files = list(env.root.glob("*/*.blob"))
    assert len(files) == 2 and files[0].name != files[1].name
    path = next((env.root / who.tenant.hex).glob("*.blob"))
    path.unlink()
    _fails(ErrorCode.RECOVERY_REQUIRED, c.read, first.document_id, first.version_id)
    assert other.catalog.read(second.document_id, second.version_id) == CONTENT
    assert c.delete(first.document_id, _command(first), "delete").state == State.DELETED


@pytest.mark.security
def test_failed_new_version_keeps_old_until_whole_document_deleted(env):
    """新版本扫描失败保留旧版，删除整个文档时一次性阻断所有历史链接。

    错误版本或过期修订均不能删除最新数据。
    """
    c = env.catalog
    first = env.publish()
    doc = first.document_id
    new = AddVersion(expected_revision=first.revision, **_file(b"new"))
    second = c.add_version(doc, new, "add")
    assert second.version == 2 and c.add_version(doc, new, "add") == second
    env.clean = False
    _fails(ErrorCode.SCAN_REQUIRED, c.process, doc, _command(second), "scan2")
    assert c.read(doc, first.version_id, generation_id=first.generation_id) == CONTENT
    _fails(ErrorCode.VERSION_CONFLICT, c.delete, doc, _command(first), "del")
    _fails(
        ErrorCode.VERSION_CONFLICT,
        c.delete,
        doc,
        _command(c.describe(doc, first.version_id)),
        "del",
    )
    deleted = c.delete(doc, _command(second), "del")
    assert deleted.state == State.DELETED and c.delete(doc, _command(second), "del") == deleted
    for old in (first, second):
        _fails(ErrorCode.ACL_DENIED, c.read, doc, old.version_id)
    _fails(ErrorCode.ACL_DENIED, c.add_version, doc, new, "add")


@pytest.mark.security
def test_path_and_archive_attacks_leave_no_registered_files(env):
    """真实构造路径和超比例压缩输入，在持久化前拒绝。

    验证数据库、私有文件及拒绝审计的实际结果。
    """
    who, c = env.identity, env.catalog
    space = env.create()
    docs = [{**_file(), "filename": "../逃逸.txt"}]
    for name in ("../attack.xml", "word/document.xml"):
        stream = io.BytesIO()
        with zipfile.ZipFile(stream, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr(name, b"x" * 500000)
        docs.append(
            {
                **_file(stream.getvalue()),
                "filename": "a.docx",
                "media_type": (
                    "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
                ),
            }
        )
    for data in docs:
        with pytest.raises(DomainError) as exc:
            c.upload(Upload(space_id=space.space_id, **data), uuid4().hex)
        assert exc.value.code in (
            ErrorCode.DOC_UNSUPPORTED,
            ErrorCode.DOC_CORRUPT,
            ErrorCode.DOC_LIMIT,
        )
    assert not list(env.root.rglob("*.blob"))
    with who.engine.begin() as conn:
        assert (
            conn.scalar(text("SELECT count(*) FROM document WHERE tenant_id=:t"), {"t": who.tenant})
            == 0
        )
        assert conn.scalar(
            text("""SELECT count(*) FROM audit_event WHERE tenant_id=:t
            AND action='knowledge.upload' AND NOT allowed"""),
            {"t": who.tenant},
        ) == len(docs)


def test_optimistic_versions_concurrent_idempotency_and_outbox(env):
    """同键追加只发生一次，两个不同命令基于同一修订只能有一个成功。

    逐项核对投影事件修订与权威记录，并验证错误重放不会另写字节。
    """
    who, c = env.identity, env.catalog
    first = env.upload()
    doc = first.document_id
    new = AddVersion(expected_revision=1, **_file())
    with ThreadPoolExecutor(2) as workers:
        results = list(workers.map(lambda _: c.add_version(doc, new, "same"), range(2)))
    assert results[0] == results[1] and results[0].version == 2
    change = AddVersion(expected_revision=2, **_file())
    _fails(ErrorCode.VERSION_CONFLICT, c.add_version, doc, change, "same")
    with ThreadPoolExecutor(2) as workers:
        pending = [workers.submit(c.add_version, doc, change, key) for key in ("a", "b")]
    ok = [f.result() for f in pending if not f.exception()]
    errors = [f.exception() for f in pending if f.exception()]
    assert len(ok) == len(errors) == 1 and errors[0].code == ErrorCode.VERSION_CONFLICT
    assert len(list(env.root.rglob("*.blob"))) == 3
    with who.engine.begin() as conn:
        assert conn.scalars(
            text("""SELECT aggregate_version FROM outbox_event
            WHERE tenant_id=:t AND aggregate_id=:doc ORDER BY 1"""),
            {"t": who.tenant, "doc": doc},
        ).all() == [1, 2, 3]
    who.remove(doc)
    _fails(ErrorCode.ACL_DENIED, c.add_version, doc, new, "same")


def test_collection_keeps_registered_raw_and_immutable_versions(env):
    """回收只清理无引用对象，触发器拦截修改版本和复活墓碑。

    校验索引前置和租户外键不会因为接口层之外的并发写入失效。
    """
    who, c = env.identity, env.catalog
    v = env.upload()
    env.blobs.put(who.tenant, uuid4(), CONTENT, hashlib.sha256(CONTENT).hexdigest())
    assert collect_orphans(who.engine, env.blobs, datetime.now(UTC)) == 1
    for change in (
        "source_ref=gen_random_uuid()",
        "state='PUBLISHED'",
        "tenant_id=gen_random_uuid()",
    ):
        with pytest.raises(IntegrityError), who.engine.begin() as conn:
            conn.execute(
                text(f"UPDATE document_version SET {change} WHERE id=:id"), {"id": v.version_id}
            )
    assert c.describe(v.document_id, v.version_id) == v
    c.delete(v.document_id, _command(v), "del")
    with pytest.raises(IntegrityError), who.engine.begin() as conn:
        conn.execute(
            text("UPDATE document_version SET state='READY' WHERE id=:id"), {"id": v.version_id}
        )


@pytest.mark.e2e
def test_controlled_api_submission_scan_publication_and_removal(env):
    """通过实际 ASGI、M01、PG、私有目录和合成审批端口验证所有文档入口。

    验证服务未装配时不会以开发切片替代，文件下载必须受控。
    """
    who = env.identity
    settings = Settings(environment="test", database_url=os.environ["INDUSTRIAL_TEST_PG_URL"])
    headers = {"Authorization": "Bearer " + who.jti}
    base = "/api/v1"
    with TestClient(create_app(settings, agent_access=who.authenticate), headers=headers) as client:
        assert client.get(base + "/knowledge-spaces").status_code == 503
    app = create_app(settings, agent_access=who.authenticate, catalog_factory=env.make)
    with TestClient(app, headers=headers) as client:

        def send(path, data, method="POST"):
            """每个请求使用新的幂等键。

            错误时保留可审查的 HTTP 状态及脱敏响应。
            """
            res = client.request(
                method, base + path, json=data, headers={"Idempotency-Key": uuid4().hex}
            )
            assert res.status_code in (200, 201), res.text
            return res.json()

        s = send("/knowledge-spaces", {"name": "样本", "kind": "project"})
        who.grant(UUID(s["space_id"]))
        assert client.get(base + "/knowledge-spaces").json()["items"] == [s]
        send(
            "/knowledge-spaces/" + s["space_id"] + "/bindings",
            {"subject_id": str(uuid4()), "active": True, "expected_revision": 1},
        )
        data = Upload(space_id=s["space_id"], **_file()).model_dump(mode="json")
        v = send("/documents/uploads", data)
        who.grant(UUID(v["document_id"]))
        path = "/documents/" + v["document_id"]
        link = base + path + "/versions/" + v["version_id"]
        assert client.get(link).json() == v
        assert client.get(link + "/content").json()["code"] == "SCAN_REQUIRED"
        for suffix in ("/process", "/publish"):
            v = send(
                path + suffix, {"version_id": v["version_id"], "expected_revision": v["revision"]}
            )
        raw = client.get(link + "/content")
        assert raw.content == CONTENT and raw.headers["cache-control"] == "no-store"
        assert "attachment" in raw.headers["content-disposition"]
        v = send(
            path + "/revoke", {"version_id": v["version_id"], "expected_revision": v["revision"]}
        )
        assert client.get(link + "/content").status_code == 403
        new = AddVersion(expected_revision=v["revision"], **_file()).model_dump(mode="json")
        v = send(path + "/versions", new)
        result = send(
            path, {"version_id": v["version_id"], "expected_revision": v["revision"]}, "DELETE"
        )
        assert result["state"] == "DELETED"


@pytest.mark.security
def test_latest_only_admin_cannot_delete_whole_document(env):
    """最新版本的管理权限不能覆盖旧版本。

    失败后两份原件都应保留，且不得提交删除事件。
    """
    who, c = env.identity, env.catalog
    first = env.upload()
    doc = first.document_id
    second = c.add_version(doc, AddVersion(expected_revision=1, **_file()), "second")
    with who.engine.begin() as conn:
        conn.execute(
            text("""
            UPDATE resource_acl SET required_object_version=:v
            WHERE tenant_id=:t AND resource_id=:doc
        """),
            {"t": who.tenant, "doc": doc, "v": str(second.version_id)},
        )
    _fails(ErrorCode.ACL_DENIED, c.delete, doc, _command(second), "all")
    who.grant(doc)
    assert c.describe(doc, first.version_id).revision == 2
    assert c.describe(doc, second.version_id) == second


@pytest.mark.security
def test_immutable_blob_hash(env):
    """永久阻断通过同步替换原件和摘要绕过扫描。

    直接覆盖已登记的大小及摘要应由数据库拒绝。
    """
    who = env.identity
    v = env.upload()
    with pytest.raises(IntegrityError), who.engine.begin() as conn:
        conn.execute(
            text("""
            UPDATE document_blob_ref SET digest=repeat('0',64),size=1
            WHERE tenant_id=:t AND document_id=:doc
        """),
            {"t": who.tenant, "doc": v.document_id},
        )


@pytest.mark.security
def test_agent_binding_refuses_non_agent_resource(env):
    """已获授权的项目编号不能冒充有效智能体。

    注册表必须核实引用类型、范围和在用状态。
    """
    who = env.identity
    bad = CreateSpace(kind="agent", name="错误绑定", agent_id=who.project)
    _fails(ErrorCode.ACL_DENIED, env.catalog.create, bad, "bad")


@pytest.mark.security
def test_replay_missing_blob_and_revoked_version(env):
    """重复上传也不能为缺失或撤销原件返回成功。

    同一命令不能在重放时自动修复、重新登记或重新授权。
    """
    who, c = env.identity, env.catalog
    data = Upload(space_id=env.create().space_id, **_file())
    v = c.upload(data, "upload")
    who.grant(v.document_id)
    assert c.upload(data, "upload") == v
    next(env.root.rglob("*.blob")).unlink()
    _fails(ErrorCode.RECOVERY_REQUIRED, c.upload, data, "upload")
    c.revoke(v.document_id, _command(v), "revoke")
    _fails(ErrorCode.ACL_DENIED, c.upload, data, "upload")


@pytest.mark.security
def test_policy_revision_changes_while_checking_generation(env):
    """索引复核耗时期间，独立连接追加更高版本的撤权策略。

    原读取请求应在交付任何字节前发现策略改变。
    """
    who = env.identity
    pub = env.publish()

    def changed(conn, original, level):
        """提交新权限版本，旧请求此前已锁定旧版本授权。

        行锁无法阻止插入新行，必须在耗时操作后再次验证。
        """
        with who.engine.begin() as external:
            external.execute(
                text("""
                INSERT INTO resource_acl(id,tenant_id,project_id,resource_id,
                    subject_id,actions,policy_revision)
                VALUES(:id,:t,:p,:doc,:actor,'[]',2)
            """),
                dict(id=uuid4(), t=who.tenant, p=who.project, doc=pub.document_id, actor=who.actor),
            )
        return env.verify(conn, original, level)

    restricted = Catalog(
        who.engine, who.access, env.blobs, retention=timedelta(days=1), verify_generation=changed
    )
    _fails(ErrorCode.ACL_DENIED, restricted.read, pub.document_id, pub.version_id)


@pytest.mark.security
@pytest.mark.parametrize("resource", ["document", "project"])
@pytest.mark.parametrize("verify_bytes", [False, True])
def test_retrieval_blocks_new_policy_during_generation_check(env, resource, verify_bytes):
    """候选与最终命中都要在外层事务中拒绝刚撤权的来源。

    第二个连接新增高版本策略，不修改被旧请求锁定的行。
    """
    who = env.identity
    published = env.publish()
    target = published.document_id if resource == "document" else who.project
    checked = []

    def changed(conn, original, level):
        """在最初授权后撤权，索引本身保持可见。

        若检索只信任首次授权，返回的将是合法代际引用。
        """
        checked.append(original.version_id)
        with who.engine.begin() as external:
            external.execute(
                text("""
                    INSERT INTO resource_acl(id,tenant_id,project_id,resource_id,
                        subject_id,actions,policy_revision)
                    VALUES(:id,:t,:p,:r,:actor,'[]',2)
                """),
                dict(id=uuid4(), t=who.tenant, p=who.project, r=target, actor=who.actor),
            )
        return env.verify(conn, original, level)

    restricted = Catalog(
        who.engine, who.access, env.blobs, retention=timedelta(days=1), verify_generation=changed
    )
    with who.engine.begin() as conn:
        _fails(
            ErrorCode.ACL_DENIED,
            restricted.retrieval_version,
            conn,
            who.access,
            uuid4(),
            published.document_id,
            published.version_id,
            published.generation_id,
            verify_bytes=verify_bytes,
        )
    assert checked == [published.version_id]


@pytest.mark.security
@pytest.mark.parametrize("explicit", [False, True])
def test_publication_rechecks_approval_before_commit(env, explicit):
    """首次发布和指定代际发布均不能依赖过期的单次审批。

    临近提交时撤销审批，目录、幂等回执及投递事件必须一起回滚。
    """
    who = env.identity
    version = env.upload()
    doc, vid = version.document_id, version.version_id
    ready = env.catalog.process(doc, _command(version), "scan")
    receipt = env.generation[vid]
    checks = []

    def verify(conn, original, level):
        """首次端口调用通过，第二次拒绝。

        使用显式代际时第一次调用由激活端口发起。
        """
        checked = env.verify(conn, original, level)
        checks.append(original.version_id)
        return checked if len(checks) == 1 else checked.model_copy(update={"approved": False})

    def activate(conn, original, level, generation, previous):
        """绑定精确候选和首发空指针。

        不向外部向量系统写入数据。
        """
        assert previous is None and generation == receipt.generation_id
        return verify(conn, original, level)

    service = Catalog(
        who.engine,
        who.access,
        env.blobs,
        retention=timedelta(days=1),
        verify_generation=verify,
        activate_generation=activate if explicit else None,
    )
    if explicit:
        command = ReindexCommand(
            **_command(ready).model_dump(), target_generation_id=receipt.generation_id
        )
        _fails(ErrorCode.INDEX_NOT_READY, service.publish, doc, _command(ready), "legacy")
        _fails(ErrorCode.APPROVAL_REQUIRED, service.reindex, doc, command, "switch")
    else:
        _fails(ErrorCode.APPROVAL_REQUIRED, service.publish, doc, _command(ready), "legacy")
    assert checks == [vid, vid]
    assert env.catalog.describe(doc, vid) == ready
    with who.engine.begin() as conn:
        assert not conn.scalar(
            text("""
            SELECT 1 FROM knowledge_command WHERE resource_id=:doc AND revision>:rev
        """),
            dict(doc=doc, rev=ready.revision),
        )
        assert not conn.scalar(
            text("""
            SELECT 1 FROM outbox_event WHERE aggregate_id=:doc AND aggregate_version>:rev
        """),
            dict(doc=doc, rev=ready.revision),
        )


@pytest.mark.security
def test_reindex_does_not_cross_agent_or_accept_unbound_switch(env):
    """按智能体和代际隔离，并通过真实迁移约束拒绝孤立切换。

    首发使用外部索引证明，后续切换没有主库绑定不能覆盖旧的合法版本。
    """
    who = env.identity
    space = env.create("agent")
    version = env.upload(space)
    doc, vid = version.document_id, version.version_id
    ready = env.catalog.process(doc, _command(version), "scan")
    active = env.generation[vid]
    calls = []

    def activate(conn, original, level, generation, previous):
        """模拟候选激活回执，与主库真正执行的约束分开。

        回执不能单独产生第二个活动绑定。
        """
        calls.append((generation, previous))
        return env.verify(conn, original, level).model_copy(update={"generation_id": generation})

    service = Catalog(
        who.engine,
        who.access,
        env.blobs,
        retention=timedelta(days=1),
        verify_generation=env.verify,
        activate_generation=activate,
        agent_version=who.service.active_version,
    )
    binding = ReindexCommand(
        **_command(ready).model_dump(), target_generation_id=active.generation_id
    )
    pub = service.reindex(doc, binding, "first")
    assert service.reindex(doc, binding, "first") == pub
    assert calls == [(active.generation_id, None)]
    target = uuid4()
    change = ReindexCommand(**_command(pub).model_dump(), target_generation_id=target)
    _fails(ErrorCode.VERSION_CONFLICT, service.reindex, doc, change, "unbound")
    assert calls[-1] == (target, active.generation_id)
    with who.engine.begin() as conn:
        for actor, generation in ((uuid4(), active.generation_id), (space.agent_id, target)):
            _fails(
                ErrorCode.ACL_DENIED,
                service.retrieval_version,
                conn,
                who.access,
                actor,
                doc,
                vid,
                generation,
                verify_bytes=True,
            )
        assert service.retrieval_version(
            conn, who.access, space.agent_id, doc, vid, active.generation_id, verify_bytes=True
        ) == (pub, active.approval_id)


@pytest.mark.security
def test_retired_agent_and_wrong_project_cannot_access_catalog(env):
    """同一租户和主体在不同项目不共享空间，不允许停用的智能体继续挂接。

    其他项目也显式发放资源读取权限，证明隔离来自主库项目过滤。
    """
    who, c = env.identity, env.catalog
    space = env.create("agent")
    v = env.upload(space)
    another = _RegistryFixture(who.engine)
    another.tenant = who.tenant
    another.actor = who.actor
    for ref in (another.project, space.space_id, v.document_id, space.agent_id):
        another.grant(ref)
    other = env.make(who.engine, another.authenticate(who.engine, another.jti, uuid4()))
    assert other.list_spaces().items == []
    _fails(ErrorCode.ACL_DENIED, other.describe, v.document_id, v.version_id)
    who.service.retire(space.agent_id, RetireAgent(expected_revision=1), "retire")
    assert c.list_spaces().items == []
    _fails(ErrorCode.ACL_DENIED, c.describe, v.document_id, v.version_id)


@pytest.mark.security
@pytest.mark.parametrize("level", [DataLevel.D2_INTERNAL, DataLevel.D4_PROHIBITED])
def test_public_scope_never_weakens_classification(env, level):
    """内部资料不能发布到公共范围，禁止下载密级也不能经过直链交付。

    即使所有者具备管理员权限及合成审批，密级检查仍然有效。
    """
    env.level = level
    c = env.catalog
    v = env.upload(env.create("public"))
    ready = c.process(v.document_id, _command(v), "scan")
    _fails(ErrorCode.DATA_RESTRICTED, c.publish, v.document_id, _command(ready), "pub")
    if level == DataLevel.D4_PROHIBITED:
        _fails(ErrorCode.DATA_RESTRICTED, c.read, v.document_id, v.version_id)
    else:
        assert c.read(v.document_id, v.version_id) == CONTENT


def test_orphan_after_real_rollback_is_not_visible(env):
    """对象完成写入后切换权限版本，真实事务必须回滚且孤儿能够回收。

    不以主动删库或人为跳过提交模拟该故障，验证写入期间的实时授权检查。
    """
    who = env.identity
    space = env.create()

    class _RevokingStore(PrivateBlobs):
        """本机写入后由第二连接提交真实撤权。

        字节落盘、撤销和失败事务各自独立。
        """

        def put(self, tenant_id, blob_id, data, digest):
            """首先真正写入字节，再撤销空间写权。

            该过程不替换数据库连接或基类校验。
            """
            super().put(tenant_id, blob_id, data, digest)
            with who.engine.begin() as external:
                external.execute(
                    text("""
                    INSERT INTO resource_acl(id,tenant_id,project_id,resource_id,
                        subject_id,actions,policy_revision)
                    VALUES(:id,:t,:p,:space,:actor,'[]',2)
                """),
                    dict(
                        id=uuid4(),
                        t=who.tenant,
                        p=who.project,
                        space=space.space_id,
                        actor=who.actor,
                    ),
                )

    c = Catalog(who.engine, who.access, _RevokingStore(env.root), retention=timedelta(days=1))
    data = Upload(space_id=space.space_id, **_file())
    _fails(ErrorCode.ACL_DENIED, c.upload, data, "rollback")
    assert len(list(env.root.rglob("*.blob"))) == 1
    with who.engine.begin() as conn:
        for table in ("document", "document_blob_ref", "document_version"):
            assert (
                conn.scalar(
                    text(f"SELECT count(*) FROM {table} WHERE tenant_id=:t"), {"t": who.tenant}
                )
                == 0
            )
    assert collect_orphans(who.engine, env.blobs, datetime.now(UTC)) == 1


def test_retention_blocks_read_and_rescan_but_allows_revocation(env):
    """短期原件过期时即使旧副本仍在磁盘，也不再放行访问和处理。

    使用数据库时钟确认到期，避免依赖宿主与服务的时钟一致性。
    """
    who = env.identity
    space = env.create()
    c = Catalog(
        who.engine, who.access, env.blobs, retention=timedelta(milliseconds=30), scanner=env.scan
    )
    data = Upload(space_id=space.space_id, **_file())
    v = c.upload(data, "temp")
    who.grant(v.document_id)
    with who.engine.begin() as conn:
        conn.execute(text("SELECT pg_sleep(0.04)"))
        assert conn.scalar(text("SELECT clock_timestamp()")) > v.retain_until
    _fails(ErrorCode.ACL_DENIED, c.describe, v.document_id, v.version_id)
    _fails(ErrorCode.ACL_DENIED, c.upload, data, "temp")
    _fails(ErrorCode.VERSION_CONFLICT, c.process, v.document_id, _command(v), "scan")
    assert c.revoke(v.document_id, _command(v), "rev").state == State.REVOKED
