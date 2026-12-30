"""M21 资产目录服务。

业务修改与权限检查共享短事务，只持有受信项目下的身份。发布审批、外部资源
和专业卡均通过显式端口读取，不复制运行状态或自动授予消费者权限。
"""

import json
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Protocol
from uuid import UUID, uuid4

from sqlalchemy import Connection, Engine, text
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from industrial_ai.contracts.errors import DomainError, ErrorCode, ErrorDetail
from industrial_ai.industry.assets.contracts import (
    AppendAsset,
    Asset,
    AssetBundle,
    AssetRevision,
    BindBundle,
    BundleSpec,
    Content,
    Data,
    Manifest,
    RegisterAsset,
    ReleaseAsset,
    asset_refs,
    bundle_template,
    check_override,
    digest,
    revision_digest,
)
from industrial_ai.platform.releases.contracts import ManifestDependency, ReleaseManifest
from industrial_ai.platform.security.contracts import Action, Principal

if TYPE_CHECKING:
    from industrial_ai.platform.security.pg_access import PgAccess


class Releases(Protocol):
    """同一主体和事务绑定的 M04 发布读取器。

    必须检查审批时效、依赖闭包摘要和每个依赖的实时访问权。
    """

    @property
    def principal(self) -> Principal:
        """受信的当前调用主体。

        不允许跨请求复用其他人的授权。
        """
        ...

    def resolve_published(self, manifest_id: UUID, *, conn: Connection) -> ReleaseManifest:
        """读取已固定的具体清单。

        不能自动追随当前生效版本。
        """
        ...


@dataclass(frozen=True, slots=True)
class AssetPorts:
    """装配层提供范围、覆盖项和专业内容核查。

    scope 必须根据当前项目检查行业、企业、工厂及智能体归属。
    allow_override 核查来源关系和实际变更字段白名单。review 核查卡摘要、
    真实依据、签核和固定的外部资源。不能用调用者提交的布尔值代替。
    """

    releases: Releases
    scope: Callable[[Connection, "PgAccess", RegisterAsset, Action], bool]
    allow_override: Callable[[Connection, "PgAccess", AssetRevision, AssetRevision], bool]
    review: Callable[[Connection, "PgAccess", AssetRevision], bool]


def _deny() -> DomainError:
    """隐藏无法访问的资产和版本。

    跨租户和不存在的资源不返回不同提示。
    """
    return DomainError(ErrorCode.ACL_DENIED, "资产不可见或未授权")


def _conflict() -> DomainError:
    """标识命令冲突、依赖错配或不可变版本不一致。

    不将客户资产标识附加到异常正文。
    """
    return DomainError(ErrorCode.VERSION_CONFLICT, "资产版本或请求不符")


class AssetCatalog:
    """按当前授权项目登记和解析固定资产版本。

    任何影响审批结果的专业内容变化都必须创建新修订。
    """

    def __init__(self, engine: Engine, access: "PgAccess", ports: AssetPorts) -> None:
        """绑定组合根的受信身份和发布端口。

        公共层资产仍需当前项目角色及逐项显式授权。
        """
        if access.project_id is None or ports.releases.principal is not access.principal:
            raise _deny()
        self.engine = engine
        self.access = access
        self.ports = ports
        self.project = access.project_id
        self.tenant = access.principal.tenant_id
        self.params = dict(
            tenant=self.tenant,
            project=self.project,
            actor=access.principal.principal_id,
            trace=access.trace_id,
        )

    @contextmanager
    def transaction(
        self, op: str, resource: UUID, action: Action = Action.READ
    ) -> Iterator[Connection]:
        """统一项目权限、短事务及脱敏审计。

        拒绝日志在失败事务之外写入，不保留客户卡片和底层异常消息。
        """
        try:
            with self.engine.begin() as conn:
                conn.execute(text("SET LOCAL lock_timeout='3s'"))
                conn.execute(text("SET LOCAL statement_timeout='10s'"))
                self.access.authorize(conn, self.project, action, "1")
                yield conn
                self.access.authorize(conn, self.project, action, "1")
                self.access.audit(conn, op, resource, allowed=True, reason="ALLOW")
            return
        except DomainError as exc:
            code = exc.code
        except IntegrityError:
            code = ErrorCode.VERSION_CONFLICT
        except SQLAlchemyError:
            code = ErrorCode.DEPENDENCY_UNAVAILABLE
        except (ValueError, KeyError, TypeError, OverflowError):
            code = ErrorCode.MODEL_SCHEMA_INVALID
        except Exception:
            code = ErrorCode.DEPENDENCY_UNAVAILABLE
        self.access.reject(self.engine, op, resource, code)
        raise DomainError(
            code,
            "资产操作未完成",
            [ErrorDetail(type="correlation_id", message=str(self.access.trace_id))],
        ) from None

    @contextmanager
    def command(
        self, op: str, resource: UUID, action: Action, data: Data, key: str
    ) -> Iterator[tuple[Connection, dict[str, Any]]]:
        """按授权主体、命令和幂等键串行化操作。

        回执只保存资源引用和管理版本。调用方重放时仍需重新读取当前权限。
        """
        with self.transaction(op, resource, action) as conn:
            if (
                type(key) is not str
                or not 1 <= len(key) <= 128
                or any(not 33 <= ord(c) <= 126 for c in key)
            ):
                raise DomainError(ErrorCode.MODEL_SCHEMA_INVALID, "无效幂等键")
            params = {
                **self.params,
                "op": op,
                "key": digest(key),
                "request": digest([str(resource), data.model_dump(mode="json")]),
            }
            lock = f"{self.tenant}/{self.project}/{self.params['actor']}/{op}/{params['key']}"
            conn.execute(
                text("SELECT pg_advisory_xact_lock(hashtextextended(:lock,0))"), {"lock": lock}
            )
            old = (
                conn.execute(
                    text(
                        "SELECT request_hash,response FROM asset_command "
                        "WHERE tenant_id=:tenant AND project_id=:project AND actor_id=:actor "
                        "AND operation=:op AND key_hash=:key"
                    ),
                    params,
                )
                .mappings()
                .first()
            )
            if old is not None:
                if params["request"] != old["request_hash"]:
                    raise _conflict()
                yield conn, old["response"]
                return
            response: dict[str, Any] = {}
            yield conn, response
            if not response:
                raise _conflict()
            conn.execute(
                text(
                    "INSERT INTO asset_command(tenant_id,project_id,actor_id,operation,"
                    "key_hash,request_hash,response,trace_id) VALUES "
                    "(:tenant,:project,:actor,:op,:key,:request,"
                    "CAST(:response AS jsonb),:trace)"
                ),
                {**params, "response": json.dumps(response)},
            )

    def _scope(self, conn: Connection, item: RegisterAsset, action: Action) -> None:
        """约束作用域选择，禁止把公共范围解释为跨租户。

        其他组织、行业和智能体的归属必须由服务端目录明确确认。
        """
        if (
            (item.scope_kind == "public" and item.scope_id != self.tenant)
            or (item.scope_kind == "project" and item.scope_id != self.project)
            or self.ports.scope(conn, self.access, item, action) is not True
        ):
            raise _deny()

    def create(self, data: RegisterAsset, key: str) -> Asset:
        """登记语义键和作用域。

        只允许在已有范围内创建，不隐式增加定义 ACL。
        """
        data = RegisterAsset.model_validate(data)
        with self.command("asset.create", self.project, Action.WRITE, data, key) as (conn, reply):
            self._scope(conn, data, Action.WRITE)
            if not reply:
                identifier = uuid4()
                conn.execute(
                    text(
                        "INSERT INTO asset(id,tenant_id,project_id,kind,asset_key,"
                        "scope_kind,scope_id,owner_id,trace_id) VALUES "
                        "(:id,:tenant,:project,:kind,:asset_key,:scope_kind,:scope_id,"
                        ":actor,:trace)"
                    ),
                    {**self.params, **data.model_dump(), "id": identifier},
                )
                reply["id"] = str(identifier)
            return Asset(
                **data.model_dump(),
                asset_id=UUID(reply["id"]),
                tenant_id=self.tenant,
                project_id=self.project,
                row_version=1,
            )

    def _asset(self, conn: Connection, identifier: UUID, action: Action = Action.READ) -> Asset:
        """逐个检查作用域和定义版本。

        跨项目只允许显式授权的行业、企业或公共层读取，修改限登记项目。
        """
        lock = "FOR SHARE" if action == Action.READ else "FOR UPDATE"
        row = (
            conn.execute(
                text(
                    "SELECT id AS asset_id,kind,asset_key,scope_kind,scope_id,"
                    "tenant_id,project_id,row_version FROM asset "
                    "WHERE tenant_id=:tenant AND id=:id " + lock
                ),
                {**self.params, "id": identifier},
            )
            .mappings()
            .first()
        )
        if row is None:
            raise _deny()
        asset = Asset.model_validate(row)
        if asset.project_id != self.project and (
            action != Action.READ or asset.scope_kind in ("agent", "project")
        ):
            raise _deny()
        self._scope(conn, asset, action)
        self.access.authorize(conn, identifier, action, str(asset.row_version))
        return asset

    def _source(self, conn: Connection, data: Content) -> None:
        """分别查验原始出处和专业卡片。

        资产权限不能代替来源对象的当前授权。
        """
        self.access.authorize(conn, data.source_ref, Action.READ, data.source_version)
        self.access.authorize(conn, data.card_ref, Action.READ, data.card_digest)

    def append(self, identifier: UUID, data: AppendAsset, key: str) -> AssetRevision:
        """对当前管理版本做 CAS 并追加不可变修订。

        只有已经发布的依赖可以登记为新版输入，新提交不能重写历史依赖。
        """
        data = AppendAsset.model_validate(data)
        with self.command("asset.append", identifier, Action.WRITE, data, key) as (conn, reply):
            asset = self._asset(conn, identifier, Action.WRITE)
            self._source(conn, data.content)
            if reply:
                # 回执只固定修订编号。重试必须同样经过依赖权限和覆盖白名单，
                # 否则撤权后仍能从幂等路径获得已失效的引用。
                item = self._read(conn, UUID(reply["id"]))
            else:
                if asset.row_version != data.expected_revision:
                    raise _conflict()
                item = AssetRevision(
                    asset=asset,
                    revision_id=uuid4(),
                    version=asset.row_version,
                    content=data.content,
                    digest=revision_digest(asset, asset.row_version, data.content),
                    manifest_id=None,
                )
            seen: dict[UUID, AssetRevision | None] = {}
            self._dependencies(conn, item, seen)
            self._recheck(conn, seen)
            self.access.authorize(conn, identifier, Action.WRITE, str(asset.row_version))
            if not reply:
                rid = item.revision_id
                conn.execute(
                    text(
                        "INSERT INTO asset_revision(id,tenant_id,asset_id,version,body,"
                        "digest,author_id,trace_id) VALUES (:rid,:tenant,:id,:version,"
                        "CAST(:body AS jsonb),:digest,:actor,:trace)"
                    ),
                    {
                        **self.params,
                        "rid": rid,
                        "id": identifier,
                        "version": item.version,
                        "body": data.content.model_dump_json(),
                        "digest": item.digest,
                    },
                )
                for ref in data.content.dependencies:
                    conn.execute(
                        text(
                            "INSERT INTO asset_dependency(tenant_id,revision_id,depends_on) "
                            "VALUES (:tenant,:rid,:ref)"
                        ),
                        {**self.params, "rid": rid, "ref": ref},
                    )
                conn.execute(
                    text(
                        "UPDATE asset SET row_version=row_version+1 "
                        "WHERE tenant_id=:tenant AND id=:id"
                    ),
                    {**self.params, "id": identifier},
                )
                reply["id"] = str(rid)
            return self._read(conn, UUID(reply["id"]))

    def _read(self, conn: Connection, revision: UUID) -> AssetRevision:
        """回读修订并核对内容摘要和依赖边。

        草稿查看也要检查原始对象权限，不能通过目录旁路读取。
        """
        row = (
            conn.execute(
                text("SELECT * FROM asset_revision WHERE tenant_id=:tenant AND id=:rid FOR SHARE"),
                {**self.params, "rid": revision},
            )
            .mappings()
            .first()
        )
        if row is None:
            raise _deny()
        asset = self._asset(conn, row["asset_id"])
        content = Content.model_validate(row["body"])
        self._source(conn, content)
        refs = conn.scalars(
            text(
                "SELECT depends_on FROM asset_dependency "
                "WHERE tenant_id=:tenant AND revision_id=:rid FOR SHARE"
            ),
            {**self.params, "rid": revision},
        ).all()
        if (
            set(refs) != set(content.dependencies)
            or revision_digest(asset, row["version"], content) != row["digest"]
        ):
            raise _conflict()
        return AssetRevision(
            asset=asset,
            revision_id=revision,
            version=row["version"],
            content=content,
            digest=row["digest"],
            manifest_id=row["manifest_id"],
        )

    def _dependencies(
        self, conn: Connection, item: AssetRevision, seen: dict[UUID, AssetRevision | None]
    ) -> tuple[AssetRevision, ...]:
        """限制单次闭包大小，逐个授权并复查覆盖来源。

        中间节点若被撤销，整条依赖必须停止服务。
        """
        children = tuple(self._resolve(conn, ref, seen) for ref in item.content.dependencies)
        if item.content.overrides is not None:
            base = next(x for x in children if x.revision_id == item.content.overrides)
            check_override(item.asset, item.content, base)
            if self.ports.allow_override(conn, self.access, item, base) is not True:
                raise _deny()
        return children

    def _template(
        self, conn: Connection, item: AssetRevision, seen: dict[UUID, AssetRevision | None]
    ) -> Manifest:
        """为物理资产和资源引用组成固定 M04 依赖清单。

        检查时间、所属模块固定引用及真实签核，缺少依据时拒绝。
        """
        content = item.content
        if not content.valid_from <= datetime.now(UTC) < content.valid_to:
            raise DomainError(ErrorCode.REVOKED, "资产不在有效期内")
        children = self._dependencies(conn, item, seen)
        kinds = {"I05": "skill", "I06": "tool", "I11": "dataset"}
        if item.kind in kinds and not any(r.kind == kinds[item.kind] for r in content.resources):
            raise DomainError(ErrorCode.MODEL_SCHEMA_INVALID, "缺少所属模块的固定版本")
        if self.ports.review(conn, self.access, item) is not True:
            raise DomainError(ErrorCode.APPROVAL_REQUIRED, "资产缺少专业审核依据")
        deps = asset_refs(children) + tuple(
            ManifestDependency(
                resource_kind=x.kind, resource_key=x.resource_key, required_version=x.version
            )
            for x in content.resources
        )
        return Manifest(
            resource_kind="industrial_asset",
            resource_key=str(item.asset_id),
            version=str(item.version),
            config={"revision_id": str(item.revision_id), "revision_digest": item.digest},
            dependencies=deps,
        )

    def _recheck(self, conn: Connection, seen: dict[UUID, AssetRevision | None]) -> None:
        """在专业签核和发布端口返回后复核整个依赖闭包。

        修订和资产行仍持有共享锁。旧 ACL 行上的锁无法阻止插入新策略，
        因此重新读取当前版本的权限，避免复用遍历前半段的过期允许结果。
        """
        for item in seen.values():
            if item is None:
                raise _conflict()
            self.access.authorize(conn, item.asset_id, Action.READ, str(item.asset.row_version))
            self._source(conn, item.content)
            if item.manifest_id is not None:
                self.access.authorize(conn, item.manifest_id, Action.READ, str(item.version))
        self.access.authorize(conn, self.project, Action.READ, "1")
        now = datetime.now(UTC)
        if any(
            item is None or not item.content.valid_from <= now < item.content.valid_to
            for item in seen.values()
        ):
            raise DomainError(ErrorCode.REVOKED, "资产不在有效期内")

    def validate(self, asset_id: UUID, revision: UUID) -> Manifest:
        """核对草稿并生成发布模板。

        模板本身没有审批效力。
        """
        with self.transaction("asset.validate", asset_id) as conn:
            entry = self._read(conn, revision)
            if entry.asset_id != asset_id:
                raise _deny()
            seen: dict[UUID, AssetRevision | None] = {revision: None}
            template = self._template(conn, entry, seen)
            seen[revision] = entry
            self._recheck(conn, seen)
            return template

    def _checked(self, conn: Connection, candidate: Manifest, manifest_id: UUID) -> None:
        """按固定清单 ID 读取有效的独立发布。

        忽略后续别名变化，但不忽略实时停用和撤权。
        """
        live = self.ports.releases.resolve_published(manifest_id, conn=conn)
        if live.manifest_id != manifest_id:
            raise _conflict()
        candidate.verify(self.tenant, live)

    def publish(self, asset_id: UUID, data: ReleaseAsset, key: str) -> AssetRevision:
        """将已审清单绑定到指定草稿，不覆盖原审批。

        重放同样要检查当前专业签核与源对象的权限。
        """
        with self.command("asset.publish", asset_id, Action.ADMIN, data, key) as (conn, reply):
            self._asset(conn, asset_id, Action.ADMIN)
            item = self._read(conn, data.revision_id)
            if item.asset_id != asset_id or item.manifest_id not in (None, data.manifest_id):
                raise _conflict()
            self._checked(conn, self._template(conn, item, {}), data.manifest_id)
            if not reply:
                conn.execute(
                    text(
                        "UPDATE asset_revision SET manifest_id=:manifest "
                        "WHERE tenant_id=:tenant AND id=:rid"
                    ),
                    {**self.params, "manifest": data.manifest_id, "rid": item.revision_id},
                )
                reply["id"] = str(item.revision_id)
            resolved = self.resolve(conn, item.revision_id)
            self.access.authorize(conn, asset_id, Action.ADMIN, str(resolved.asset.row_version))
            return resolved

    def _resolve(
        self, conn: Connection, revision: UUID, seen: dict[UUID, AssetRevision | None]
    ) -> AssetRevision:
        """解析不可变依赖闭包，在正在访问的节点上检测循环。

        单次最多 256 项和 16 层，避免授权读取无界增长。
        """
        if revision in seen:
            cached = seen[revision]
            if cached is None:
                raise _conflict()
            return cached
        if len(seen) >= 256 or sum(x is None for x in seen.values()) >= 16:
            raise DomainError(ErrorCode.PLAN_LIMIT, "资产闭包过大")
        seen[revision] = None
        item = self._read(conn, revision)
        if item.manifest_id is None:
            raise DomainError(ErrorCode.APPROVAL_REQUIRED, "资产尚未批准")
        self._checked(conn, self._template(conn, item, seen), item.manifest_id)
        seen[revision] = item
        return item

    def resolve(self, conn: Connection, revision: UUID) -> AssetRevision:
        """在外层事务为当前主体读取可用的业务修订。

        调用方须保留同一事务到业务引用写入为止。
        """
        self.access.authorize(conn, self.project, Action.READ, "1")
        seen: dict[UUID, AssetRevision | None] = {}
        item = self._resolve(conn, revision, seen)
        self._recheck(conn, seen)
        return item

    def _bundle_template(
        self, conn: Connection, spec: BundleSpec, manifest_id: UUID | None = None
    ) -> Manifest:
        """逐项读取明确列举的版本，并共享依赖读取缓存。

        缓存不跨事务或跨授权主体复用。
        """
        seen: dict[UUID, AssetRevision | None] = {}
        candidate = bundle_template(
            spec, tuple(self._resolve(conn, r, seen) for r in spec.revisions)
        )
        if manifest_id is not None:
            self._checked(conn, candidate, manifest_id)
        self._recheck(conn, seen)
        return candidate

    def validate_bundle(self, spec: BundleSpec) -> Manifest:
        """按照当前权限生成资产包模板。

        不自动选取更新版本。
        """
        with self.transaction("bundle.validate", self.project) as conn:
            return self._bundle_template(conn, spec)

    def bind_bundle(self, data: BindBundle, key: str) -> AssetBundle:
        """绑定外部审批后的固定包，并保留旧包。

        包版本唯一约束防止重复登记相同语义键的不同内容。
        """
        with self.command("bundle.bind", self.project, Action.ADMIN, data, key) as (conn, reply):
            candidate = self._bundle_template(conn, data.spec, data.manifest_id)
            checksum = candidate.config["bundle_digest"]
            if not reply:
                uid = uuid4()
                conn.execute(
                    text(
                        "INSERT INTO asset_bundle(id,tenant_id,project_id,bundle_key,"
                        "version,body,digest,manifest_id,author_id,trace_id) "
                        "VALUES (:id,:tenant,:project,:name,:version,CAST(:body AS jsonb),"
                        ":digest,:manifest,:actor,:trace)"
                    ),
                    {
                        **self.params,
                        "id": uid,
                        "name": data.spec.bundle_key,
                        "version": data.spec.version,
                        "body": data.spec.model_dump_json(),
                        "digest": checksum,
                        "manifest": data.manifest_id,
                    },
                )
                reply["id"] = str(uid)
            return AssetBundle(**data.model_dump(), bundle_id=UUID(reply["id"]), digest=checksum)

    def bundle(self, conn: Connection, bundle_id: UUID) -> AssetBundle:
        """从当前项目取回资产包并逐级复核发布。

        拥有包的读取权不能代替每个依赖的授权。
        """
        self.access.authorize(conn, self.project, Action.READ, "1")
        row = (
            conn.execute(
                text(
                    "SELECT * FROM asset_bundle WHERE tenant_id=:tenant "
                    "AND project_id=:project AND id=:id FOR SHARE"
                ),
                {**self.params, "id": bundle_id},
            )
            .mappings()
            .first()
        )
        if row is None:
            raise _deny()
        self.access.authorize(conn, bundle_id, Action.READ, str(row["version"]))
        spec = BundleSpec.model_validate(row["body"])
        candidate = self._bundle_template(conn, spec, row["manifest_id"])
        if (
            spec.version != row["version"]
            or spec.bundle_key != row["bundle_key"]
            or candidate.config["bundle_digest"] != row["digest"]
        ):
            raise _conflict()
        self.access.authorize(conn, bundle_id, Action.READ, str(row["version"]))
        return AssetBundle(
            spec=spec, manifest_id=row["manifest_id"], bundle_id=bundle_id, digest=row["digest"]
        )

    def page(self, *, bundles: bool, cursor: UUID | None, limit: int) -> list[Asset | AssetBundle]:
        """先过滤无权资源，再按编号分页。

        原始授权失败以外的异常不能静默省略。满页时用最后一个对象编号续读。
        """
        if type(limit) is not int or not 1 <= limit <= 50:
            raise DomainError(ErrorCode.MODEL_SCHEMA_INVALID, "分页上限无效")
        output: list[Asset | AssetBundle] = []
        with self.transaction("asset.list", self.project) as conn:
            fetch = self.bundle if bundles else self._asset
            table = "asset_bundle" if bundles else "asset"
            if cursor is not None:
                fetch(conn, cursor)
            while len(output) < limit:
                ids = conn.scalars(
                    text(
                        "SELECT id FROM " + table + " WHERE tenant_id=:tenant "
                        "AND (CAST(:cursor AS uuid) IS NULL OR id>:cursor) ORDER BY id LIMIT 100"
                    ),
                    {**self.params, "cursor": cursor},
                ).all()
                for identifier in ids:
                    cursor = identifier
                    try:
                        output.append(fetch(conn, identifier))
                    except DomainError as exc:
                        if exc.code != ErrorCode.ACL_DENIED:
                            raise
                    if len(output) == limit:
                        break
                if len(ids) < 100:
                    break
            return output
