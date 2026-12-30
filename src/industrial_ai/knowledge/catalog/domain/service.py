"""M11 目录、隔离上传和原版引用的领域服务。

约束：每次权限活检，元数据事务原子；扫描与原件读取有硬尺寸上限。
边界：无 HTTP/生产装配，不导入 M04；PG、真实身份和索引由独立端口提供。
"""

import hashlib
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import datetime
from typing import Literal
from uuid import UUID, uuid4

from industrial_ai.contracts.errors import DomainError, ErrorCode, ErrorDetail
from industrial_ai.knowledge.catalog.domain.isolation import ContentRejected, QuarantineObjects
from industrial_ai.knowledge.catalog.domain.models import (
    Binding,
    CatalogState,
    Context,
    DocumentVersion,
    GenerationRef,
    KnowledgeSpace,
    State,
    Upload,
)
from industrial_ai.knowledge.catalog.domain.pagination import CatalogCursor, CatalogPage, paginate
from industrial_ai.knowledge.catalog.domain.ports import (
    AuthorizationPort,
    CatalogRepository,
    IndexPort,
)
from industrial_ai.knowledge.catalog.domain.recovery import (
    RecoveryItem,
    RecoveryPolicy,
    RecoveryReceipt,
    inspect_objects,
)
from industrial_ai.knowledge.catalog.domain.scan_result import (
    require_scanned_format,
    validate_result,
)


class _CatalogError(DomainError):
    """区分本服务已脱敏的错误和端口错误。

    约束：本地文案和关联标识只由目录服务生成。
    边界：端口自带 trace 不能作为跳过脱敏的依据。
    """


class CatalogService:
    """协调权限、目录事务与隔离原件。

    约束：端口必须显式注入，无默认允许或内存生产实现。
    边界：对象写入和数据库非原子；失败对象只能停留隔离区等待受控对账。
    """

    def __init__(
        self,
        repository: CatalogRepository,
        authorization: AuthorizationPort,
        objects: QuarantineObjects,
        index: IndexPort,
        clock: Callable[[], datetime],
    ) -> None:
        """绑定依赖但不连接外部服务。

        约束：时钟必须带时区，授权实现负责当前可信身份核验。
        边界：构造不会授予空间权限或创建数据库。
        """
        self._repository = repository
        self._authorization = authorization
        self._objects = objects
        self._index = index
        self._clock = clock

    @contextmanager
    def _transaction(self, context: Context) -> Iterator[CatalogState]:
        """包装事务错误，保留分类与请求关联。

        约束：只转换明确的依赖 I/O 和超时，不吞掉未预料异常。
        边界：错误消息不包含系统路径；原始异常仍以 cause 保留供受控诊断。
        """
        try:
            with self._repository.transaction() as state:
                yield state
        except _CatalogError:
            raise
        except DomainError as exc:
            raise self._fail(context, exc.code, "目录操作未完成", retryable=exc.retryable) from exc
        except TimeoutError as exc:
            raise self._fail(context, ErrorCode.DEADLINE_EXCEEDED, "目录依赖超时") from exc
        except OSError as exc:
            raise self._fail(context, ErrorCode.DEPENDENCY_UNAVAILABLE, "目录依赖不可用") from exc

    @staticmethod
    def _fail(
        context: Context, code: ErrorCode, message: str, *, retryable: bool | None = None
    ) -> DomainError:
        """生成可关联且不泄漏正文的冻结错误。

        约束：错误关联 trace，不携带文件名、来源或对象存储路径。
        边界：只使用现有错误枚举，不修改公共契约。
        """
        return _CatalogError(
            code,
            message,
            [ErrorDetail(type="trace_id", message=str(context.trace_id))],
            retryable=retryable,
        )

    def _current_time(self, context: Context, *retention_limits: datetime) -> datetime:
        """用一次可信采样校验截止时间和所有相关保留期限。

        约束：端口等待也计入耗时，等于期限即拒绝。
        边界：管理已过期资料仍受请求截止时间约束。
        """
        now = self._clock()
        if now.tzinfo is None or now.utcoffset() is None:
            raise self._fail(context, ErrorCode.DEPENDENCY_UNAVAILABLE, "安全时钟不可用")
        if now >= context.deadline_at:
            raise self._fail(context, ErrorCode.DEADLINE_EXCEEDED, "目录操作截止时间已到")
        if any(now >= limit for limit in retention_limits):
            raise self._fail(context, ErrorCode.REVOKED, "资料保留期限已结束")
        return now

    def _require(
        self,
        context: Context,
        space: KnowledgeSpace,
        action: str,
        version: DocumentVersion | None = None,
    ) -> None:
        """按实际资源范围核验当前权限。

        约束：租户/项目/Agent 上下文必须精确匹配，公共类型不能绕过。
        边界：缺失与越权均不暴露资源是否存在；下游错误补 trace 后上抛。
        """
        now = self._current_time(context)
        if (
            context.tenant_id != space.tenant_id
            or (space.project_id is not None and context.project_id != space.project_id)
            or (space.agent_id is not None and context.agent_id != space.agent_id)
        ):
            raise self._fail(context, ErrorCode.ACL_DENIED, "资源操作未授权")
        try:
            self._authorization.require(context, space, action, version, now)
        except DomainError as exc:
            raise self._fail(
                context, exc.code, "资源操作未获当前授权", retryable=exc.retryable
            ) from exc
        if action in {"revoke", "delete"}:
            self._current_time(context)
        elif version is None:
            self._current_time(context, space.retention_until)
        else:
            self._current_time(context, space.retention_until, version.retention_until)

    def _space(self, state: CatalogState, context: Context, space_id: UUID) -> KnowledgeSpace:
        """在事务内读取空间，隐藏跨租户存在性。

        约束：后续动作仍需 _require 检查项目和权限。
        边界：缺失和其他租户返回同一个错误。
        """
        space = state.spaces.get(space_id)
        if space is None or space.tenant_id != context.tenant_id:
            raise self._fail(context, ErrorCode.ACL_DENIED, "资源操作未授权")
        return space

    def _version(
        self,
        state: CatalogState,
        context: Context,
        version_id: UUID,
        action: str,
    ) -> tuple[KnowledgeSpace, DocumentVersion]:
        """获取当前原版和它的权限范围。

        约束：精确到原版的权限检查发生在状态或元数据返回之前。
        边界：终态不因旧索引、旧链接或旧请求而复活。
        """
        version = state.versions.get(version_id)
        if version is None or version.tenant_id != context.tenant_id:
            raise self._fail(context, ErrorCode.ACL_DENIED, "资源操作未授权")
        space = self._space(state, context, version.space_id)
        self._require(context, space, action, version)
        if version.state in {State.REVOKED, State.DELETED} and action not in {"revoke", "delete"}:
            raise self._fail(context, ErrorCode.REVOKED, "资料已失效")
        return space, version

    @staticmethod
    def _event(state: CatalogState, context: Context, version_id: UUID, operation: str) -> None:
        """将脱敏领域事件加入同一事务。

        约束：仅记录 ID、动作和 trace，不含原文、来源、文件名。
        边界：生产适配器须把事件转为同事务审计/outbox，不能只留进程内存。
        """
        state.events.append((uuid4(), context.tenant_id, version_id, operation, context.trace_id))

    def create_space(self, context: Context, space: KnowledgeSpace) -> KnowledgeSpace:
        """创建具有显式所有者的知识空间。

        约束：要求当前 create 权限；不隐式给所有者授予操作权限。
        边界：重复相同定义幂等，变更定义必须另行授权流程。
        """
        with self._transaction(context) as state:
            self._require(context, space, "create")
            if space.owner_id != context.actor_id or space.created_at > self._clock():
                raise self._fail(context, ErrorCode.ACL_DENIED, "空间所有权无效")
            current = state.spaces.get(space.id)
            if current is not None and current != space:
                raise self._fail(context, ErrorCode.VERSION_CONFLICT, "空间定义冲突")
            state.spaces[space.id] = space
            if current is None:
                self._event(state, context, space.id, "space_created")
            return space

    def _upload_base(
        self, state: CatalogState, context: Context, space: KnowledgeSpace, command: Upload
    ) -> DocumentVersion | None:
        """定位并核验追加所依据的精确版本。

        约束：落盘前后均在同一事务检查墓碑、版本、空间归属和前版授权。
        边界：首版没有前版，仍须满足零初始版本与空间权限。
        """
        if (context.tenant_id, space.id, command.document_id) in state.tombstones:
            raise self._fail(context, ErrorCode.REVOKED, "资料已失效")
        siblings = [
            v
            for v in state.versions.values()
            if v.tenant_id == context.tenant_id and v.document_id == command.document_id
        ]
        if any(v.space_id != space.id for v in siblings):
            raise self._fail(context, ErrorCode.VERSION_CONFLICT, "文档所属空间冲突")
        previous = max(siblings, key=lambda v: v.version, default=None)
        if (previous.version if previous else 0) != command.expected_version:
            raise self._fail(context, ErrorCode.VERSION_CONFLICT, "原件版本冲突")
        if previous is not None:
            self._require(context, space, "upload", previous)
            if command.classification < max(v.classification for v in siblings):
                raise self._fail(context, ErrorCode.DATA_RESTRICTED, "原件分级不可自动降低")
        return previous

    def upload(
        self, context: Context, space_id: UUID, command: Upload, content: bytes
    ) -> DocumentVersion:
        """上传原件至隔离区并登记不可读版本。

        约束：幂等键按租户/主体/空间隔离，摘要绑定所有字段和字节。
        边界：新版本不会替换旧版；事务失败留下的对象仍不可读，且不自动重试。
        """
        with self._transaction(context) as state:
            space = self._space(state, context, space_id)
            self._require(context, space, "upload")
            self._objects.validate_upload(command, content)
            if (
                command.retention_until > space.retention_until
                or command.retention_until <= self._current_time(context, space.retention_until)
            ):
                raise self._fail(context, ErrorCode.DOC_LIMIT, "原件保留期限不合法")
            doc_key = (context.tenant_id, space_id, command.document_id)
            if doc_key in state.tombstones:
                raise self._fail(context, ErrorCode.REVOKED, "资料已失效")
            digest = hashlib.sha256(content).hexdigest()
            request_hash = hashlib.sha256((command.model_dump_json() + digest).encode()).hexdigest()
            key = (context.tenant_id, context.actor_id, space_id, command.idempotency_key)
            prior = state.commands.get(key)
            if prior is not None:
                if prior[0] != request_hash:
                    raise self._fail(context, ErrorCode.VERSION_CONFLICT, "幂等命令内容冲突")
                _, result = self._version(state, context, prior[1], "upload")
                return result
            previous = self._upload_base(state, context, space, command)
            blob_id = self._objects.put(context.tenant_id, content)
            self._require(context, space, "upload")
            if self._upload_base(state, context, space, command) != previous:
                raise self._fail(context, ErrorCode.VERSION_CONFLICT, "原件前版已变化")
            limit = previous.retention_until if previous else space.retention_until
            created_at = self._current_time(context, space.retention_until, limit)
            if command.retention_until <= created_at:
                raise self._fail(context, ErrorCode.DOC_LIMIT, "原件保留期限不合法")
            version = DocumentVersion(
                id=uuid4(),
                tenant_id=context.tenant_id,
                space_id=space_id,
                document_id=command.document_id,
                version=command.expected_version + 1,
                blob_id=blob_id,
                sha256=digest,
                size=len(content),
                filename=command.filename,
                media_type=command.media_type,
                source_ref=command.source_ref,
                owner_id=context.actor_id,
                classification=command.classification,
                retention_until=command.retention_until,
                created_at=created_at,
                trace_id=context.trace_id,
            )
            state.versions[version.id] = version
            state.commands[key] = (request_hash, version.id)
            self._event(state, context, version.id, "quarantined")
            return version

    def scan(self, context: Context, version_id: UUID) -> DocumentVersion:
        """执行真实本地内容检查并记录结果。

        约束：只能扫描隔离版本，成功后再次活检权限再转 READY。
        边界：明确内容失败先记 FAILED；结果缺失/过期或依赖故障保持隔离，无自动重试。
        """
        failure: DomainError | None = None
        with self._transaction(context) as state:
            space, version = self._version(state, context, version_id, "scan")
            if version.state != State.QUARANTINED:
                raise self._fail(context, ErrorCode.VERSION_CONFLICT, "该状态不可扫描")
            try:
                receipt = self._objects.scan_result(version, self._current_time(context))
                validate_result(version, receipt, self._current_time(context))
                self._objects.get(version)
            except DomainError as exc:
                if not isinstance(exc.__cause__, ContentRejected):
                    raise
                self._require(context, space, "scan", version)
                failure = self._fail(context, exc.code, "隔离扫描失败", retryable=exc.retryable)
                result = version.model_copy(
                    update={
                        "state": State.FAILED,
                        "failure_code": exc.code.value,
                        "row_version": version.row_version + 1,
                    }
                )
            else:
                self._require(context, space, "scan", version)
                now = self._current_time(context, space.retention_until, version.retention_until)
                revision = validate_result(version, receipt, now)
                result = version.model_copy(
                    update={
                        "state": State.READY,
                        "scanner_revision": revision,
                        "row_version": version.row_version + 1,
                    }
                )
            state.versions[version_id] = result
            self._event(state, context, version_id, result.state.value)
        if failure is not None:
            raise failure
        return result

    def _generation(self, context: Context, version: DocumentVersion) -> GenerationRef:
        """核验索引端口返回的精确版本绑定。

        约束：内容、租户、空间、版本、计数和核验引用必须一致。
        边界：端口不可用时 fail-closed，不降级为未核验发布。
        """
        try:
            generation = self._index.verified_generation(version)
        except DomainError as exc:
            raise self._fail(context, exc.code, "索引核验不可用", retryable=exc.retryable) from exc
        if (
            generation.tenant_id != version.tenant_id
            or generation.space_id != version.space_id
            or generation.version_id != version.id
            or generation.sha256 != version.sha256
            or generation.expected_count != generation.actual_count
        ):
            raise self._fail(context, ErrorCode.INDEX_NOT_READY, "索引代次不匹配")
        return generation

    def _confirm_generation(
        self, context: Context, version: DocumentVersion, expected: GenerationRef
    ) -> None:
        """在原件读取和发布或检索授权之后复核代次。

        约束：两次核验的完整记录必须一致，同摘要不能替代同代次。
        边界：跨端口提交仍需权威适配器提供修订栅栏。
        """
        if self._generation(context, version) != expected:
            raise self._fail(context, ErrorCode.INDEX_NOT_READY, "索引核验记录已变化")

    def publish(
        self, context: Context, version_id: UUID, expected_row_version: int
    ) -> DocumentVersion:
        """发布已扫描且已核验索引的版本。

        约束：发布授权由权威端口实时判断，不借用 M04 未通过功能路径。
        边界：仅推进 M11 文档状态，不能替代全局 release 审批或验收。
        """
        with self._transaction(context) as state:
            space, version = self._version(state, context, version_id, "publish")
            if version.row_version != expected_row_version:
                raise self._fail(context, ErrorCode.VERSION_CONFLICT, "资料状态版本冲突")
            if version.state != State.READY or not version.scanner_revision:
                raise self._fail(context, ErrorCode.SCAN_REQUIRED, "资料尚未通过扫描")
            require_scanned_format(version)
            self._objects.get(version)
            generation = self._generation(context, version)
            self._require(context, space, "publish", version)
            self._confirm_generation(context, version, generation)
            self._current_time(context, space.retention_until, version.retention_until)
            result = version.model_copy(
                update={
                    "state": State.PUBLISHED,
                    "generation_id": generation.id,
                    "row_version": version.row_version + 1,
                }
            )
            state.versions[version_id] = result
            self._event(state, context, version_id, "published")
            return result

    def _read(
        self,
        state: CatalogState,
        context: Context,
        version_id: UUID,
        retrieval: bool,
        *,
        link: tuple[KnowledgeSpace, Literal["bind", "read"]] | None = None,
    ) -> bytes:
        """读取前后活检当前状态和权限。

        约束：原件下载至少 READY；检索必须 PUBLISHED 并核对当前代次。
        边界：缺失原件、撤权、索引残留都不返回缓存正文。
        """
        action = "retrieve" if retrieval else "read"
        space, version = self._version(state, context, version_id, action)
        if version.state not in {State.READY, State.PUBLISHED} or not version.scanner_revision:
            raise self._fail(context, ErrorCode.SCAN_REQUIRED, "资料不可读取")
        require_scanned_format(version)
        generation = None
        if retrieval:
            if version.state != State.PUBLISHED:
                raise self._fail(context, ErrorCode.INDEX_NOT_READY, "资料未发布")
            generation = self._generation(context, version)
            if generation.id != version.generation_id:
                raise self._fail(context, ErrorCode.INDEX_NOT_READY, "索引代次已失效")
        content = self._objects.get(version)
        self._require(context, space, action, version)
        if generation is not None:
            self._confirm_generation(context, version, generation)
        limits = [space.retention_until, version.retention_until]
        if link is not None:
            target, target_action = link
            if target_action == "bind":
                self._require(context, space, "share", version)
            self._require(context, target, target_action)
            limits.append(target.retention_until)
        self._current_time(context, *limits)
        self._event(state, context, version_id, action)
        return content

    def read(self, context: Context, version_id: UUID, *, retrieval: bool = False) -> bytes:
        """返回经过授权和状态检查的原件。

        约束：每次都回查权威仓储，不信任调用者提供的旧版本快照。
        边界：无分块流式读取；正文上限 1 MiB，出站前再次活检。
        """
        with self._transaction(context) as state:
            return self._read(state, context, version_id, retrieval)

    def _check_page_retention(
        self,
        context: Context,
        scope: KnowledgeSpace,
        items: tuple[DocumentVersion | KnowledgeSpace, ...],
    ) -> None:
        """防止后续授权等待期间已通过检查的条目到期。

        约束：事务内最后一次授权后，以同一时点复核整页，截止时间优先。
        边界：空页也校验父空间或页外锚点，不提供跨端口原子快照。
        """
        self._current_time(
            context, scope.retention_until, *(item.retention_until for item in items)
        )

    def list_versions(
        self,
        context: Context,
        space_id: UUID,
        *,
        after: UUID | None = None,
        limit: int = 50,
    ) -> tuple[DocumentVersion, ...]:
        """按稳定 ID 游标返回已授权目录版本。

        约束：页大小 1..200，每条版本均活检；不向调用者提供未授权总数。
        边界：撤销、删除、过期和无权版本排除；依赖故障必须整体失败。
        """
        with self._transaction(context) as state:
            space = self._space(state, context, space_id)
            self._require(context, space, "list")
            if type(limit) is not int or not 1 <= limit <= 200:
                raise self._fail(context, ErrorCode.DOC_LIMIT, "目录页大小超限")
            if after is not None and not isinstance(after, UUID):
                raise self._fail(context, ErrorCode.DOC_LIMIT, "目录游标无效")
            candidates = self._visible_versions(state, context, space, None)
            result = tuple(v for v in candidates if after is None or v.id.int > after.int)[:limit]
            self._require(context, space, "list")
            for version in result:
                self._require(context, space, "list", version)
            self._check_page_retention(context, space, result)
            return result

    def bind(self, context: Context, version_id: UUID, target_space_id: UUID) -> Binding:
        """在同租户目标空间创建显式原版链接。

        约束：需要源 share 与目标 bind 两侧权限，且原版已发布。
        边界：链接不复制原文，也不会给受益主体自动授予源读取权。
        """
        with self._transaction(context) as state:
            _, version = self._version(state, context, version_id, "share")
            target = self._space(state, context, target_space_id)
            self._require(context, target, "bind")
            if version.state != State.PUBLISHED:
                raise self._fail(context, ErrorCode.INDEX_NOT_READY, "只有发布原版可引用")
            self._read(state, context, version_id, True, link=(target, "bind"))
            for binding in state.bindings.values():
                if binding.target_space_id == target_space_id and binding.version_id == version_id:
                    return binding
            result = Binding(
                id=uuid4(),
                tenant_id=context.tenant_id,
                target_space_id=target_space_id,
                version_id=version_id,
                created_by=context.actor_id,
                trace_id=context.trace_id,
            )
            state.bindings[result.id] = result
            self._event(state, context, version_id, "bound")
            return result

    def read_binding(self, context: Context, binding_id: UUID) -> bytes:
        """通过链接读取精确原版。

        约束：同时活检目标空间和源文档；新上传不改变已有链接版本。
        边界：源或目标撤权后立即拒绝，即使链接和索引记录仍存在。
        """
        with self._transaction(context) as state:
            binding = state.bindings.get(binding_id)
            if binding is None or binding.tenant_id != context.tenant_id:
                raise self._fail(context, ErrorCode.ACL_DENIED, "资源操作未授权")
            target = self._space(state, context, binding.target_space_id)
            self._require(context, target, "read")
            return self._read(state, context, binding.version_id, True, link=(target, "read"))

    def invalidate(self, context: Context, version_id: UUID, *, delete: bool = False) -> None:
        """撤销或删除文档全部版本并写入墓碑。

        约束：先阻断所有版本读取，旧事件/幂等上传不能重新创建该文档。
        边界：不立即删除磁盘原件，保留规则和物理清理等待 A10/A01 确认。
        """
        action = "delete" if delete else "revoke"
        with self._transaction(context) as state:
            space, version = self._version(state, context, version_id, action)
            key = (version.tenant_id, version.space_id, version.document_id)
            affected = [
                item
                for item in state.versions.values()
                if (item.tenant_id, item.space_id, item.document_id) == key
            ]
            for item in affected:
                if item.id != version_id:
                    self._require(context, space, action, item)
            state.tombstones.setdefault(key, self._current_time(context))
            for item in affected:
                status = State.DELETED if delete or item.state == State.DELETED else State.REVOKED
                if item.state == status:
                    continue
                state.versions[item.id] = item.model_copy(
                    update={"state": status, "row_version": item.row_version + 1}
                )
                self._event(state, context, item.id, action)

    def cancel(self, context: Context, version_id: UUID) -> None:
        """取消尚未扫描的隔离上传。

        约束：只改为失败终态，不删除历史原件、不影响旧合法版本。
        边界：无重试；后续可用新幂等键创建新版本。
        """
        with self._transaction(context) as state:
            _, version = self._version(state, context, version_id, "upload")
            if version.state != State.QUARANTINED:
                raise self._fail(context, ErrorCode.VERSION_CONFLICT, "当前状态不可取消")
            state.versions[version_id] = version.model_copy(
                update={
                    "state": State.FAILED,
                    "failure_code": ErrorCode.RECOVERY_REQUIRED.value,
                    "row_version": version.row_version + 1,
                }
            )
            self._event(state, context, version_id, "cancelled")

    def plan_recovery(
        self,
        context: Context,
        space_id: UUID,
        *,
        receipts: tuple[RecoveryReceipt, ...] = (),
        policy: RecoveryPolicy | None = None,
    ) -> tuple[RecoveryItem, ...]:
        """在权限活检和目录事务内生成只读对象核对结果。

        约束：要求专用租户维护权限，前后再鉴权；没有物理删除入口。
        边界：生产回执必须由批准的权威适配器提供；当前仅支持本地合成演练。
        """
        with self._transaction(context) as state:
            space = self._space(state, context, space_id)
            self._require(context, space, "reconcile_tenant")
            result = inspect_objects(
                self._objects,
                state,
                context.tenant_id,
                space_id,
                receipts,
                policy if policy is not None else RecoveryPolicy(),
                self._clock(),
            )
            self._require(context, space, "reconcile_tenant")
            return result

    def _visible_versions(
        self,
        state: CatalogState,
        context: Context,
        space: KnowledgeSpace,
        document_id: UUID | None,
    ) -> tuple[DocumentVersion, ...]:
        """收集本次确有权限的版本快照。

        约束：每个版本当前活检，系统故障不当作空结果。
        边界：仅在当前事务内使用，不缓存权限结果。
        """
        result = []
        for version in sorted(state.versions.values(), key=lambda item: item.id.int):
            if (
                version.tenant_id != context.tenant_id
                or version.space_id != space.id
                or (document_id is not None and version.document_id != document_id)
                or version.state in {State.REVOKED, State.DELETED}
            ):
                continue
            try:
                self._require(context, space, "list", version)
            except DomainError as exc:
                if exc.code in {ErrorCode.ACL_DENIED, ErrorCode.REVOKED}:
                    continue
                raise
            result.append(version)
        return tuple(result)

    def page_versions(
        self,
        context: Context,
        space_id: UUID,
        *,
        document_id: UUID | None = None,
        cursor: CatalogCursor | None = None,
        limit: int = 50,
    ) -> CatalogPage[DocumentVersion]:
        """按范围绑定游标查询空间或单文档版本。

        约束：每页重做权限；版本/状态/成员变化使旧快照冲突。
        边界：原 list_versions 和 DTO 保留；新游标只在模块内部使用。
        """
        with self._transaction(context) as state:
            space = self._space(state, context, space_id)
            self._require(context, space, "list")
            if document_id is not None and not isinstance(document_id, UUID):
                raise self._fail(context, ErrorCode.DOC_LIMIT, "文档查询标识无效")
            versions = self._visible_versions(state, context, space, document_id)
            page = paginate(
                versions,
                tuple(v.id for v in versions),
                tuple(v.model_dump_json() for v in versions),
                context,
                space_id,
                "versions:" + str(document_id),
                cursor,
                limit,
            )
            self._require(context, space, "list")
            for version in page.items:
                self._require(context, space, "list", version)
            self._check_page_retention(context, space, page.items)
            return page

    def page_spaces(
        self,
        context: Context,
        anchor_space_id: UUID,
        *,
        cursor: CatalogCursor | None = None,
        limit: int = 50,
    ) -> CatalogPage[KnowledgeSpace]:
        """列出与获授权锚点同项目/Agent 分区的空间。

        约束：锚点和每个空间都须实时许可，跨分区不返回名称或计数。
        边界：不把公共/企业标记当作通配符；新方法不扩展公共契约。
        """
        with self._transaction(context) as state:
            anchor = self._space(state, context, anchor_space_id)
            self._require(context, anchor, "list")
            spaces = []
            for space in sorted(state.spaces.values(), key=lambda item: item.id.int):
                if (space.tenant_id, space.project_id, space.agent_id) != (
                    context.tenant_id,
                    anchor.project_id,
                    anchor.agent_id,
                ):
                    continue
                try:
                    self._require(context, space, "list")
                except DomainError as exc:
                    if exc.code in {ErrorCode.ACL_DENIED, ErrorCode.REVOKED}:
                        continue
                    raise
                spaces.append(space)
            page = paginate(
                tuple(spaces),
                tuple(s.id for s in spaces),
                tuple(s.model_dump_json() for s in spaces),
                context,
                anchor_space_id,
                "spaces",
                cursor,
                limit,
            )
            self._require(context, anchor, "list")
            for space in page.items:
                self._require(context, space, "list")
            self._check_page_retention(context, anchor, page.items)
            return page
