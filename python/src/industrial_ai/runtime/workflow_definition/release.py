"""对指定工作流修订编译、限制调试并绑定经 M04 审批的发布。

这里不更新活跃指针，历史运行必须携带 M09 已经固定的清单。
"""

from collections.abc import Callable
from datetime import UTC, datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field
from sqlalchemy import Connection, text

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.platform.releases.contracts import (
    ManifestDependency,
    ReleaseManifest,
    ReleaseState,
)
from industrial_ai.platform.security.contracts import Action
from industrial_ai.runtime.agent_registry.service import ReleaseReader
from industrial_ai.runtime.workflow_definition.catalog import NodeCatalog
from industrial_ai.runtime.workflow_definition.compiler import (
    CompiledIR,
    Compiler,
    InvalidFlow,
    Issue,
)
from industrial_ai.runtime.workflow_definition.contracts import (
    Contract,
    Key,
    StoredRevision,
    Version,
    canonical,
    digest,
)
from industrial_ai.runtime.workflow_definition.service import WorkflowRegistry

Fingerprint = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]


class Selection(Contract):
    """精确的编译来源。

    修订编号不能随活跃别名或定义最新版本移动。
    """

    revision_id: UUID


class Artifact(Selection):
    """用于申请 M04 审批的编译结果摘要。

    依赖来自实际受信解析端，调用方不能从请求体指定替代闭包。
    """

    workflow_id: UUID
    ir_digest: Fingerprint
    revision_digest: Fingerprint
    workflow_key: Key
    version: Version
    dependencies: tuple[ManifestDependency, ...]

    def manifest(self) -> dict[str, object]:
        """生成待提交给 M04 的模板。

        不填充任何审批、测试或发布结果。
        """
        return dict(
            resource_kind="workflow",
            resource_key=self.workflow_key,
            version=str(self.version),
            dependencies=[d.model_dump(mode="json") for d in self.dependencies],
            config=self.model_dump(
                exclude={"workflow_key", "version", "dependencies"}, mode="json"
            ),
        )


class Compilation(Selection):
    """供编辑器重看已编译结构的只读概览。

    只包含调试所需的拓扑和端口，不暴露执行参数、授权摘要或图正文。
    """

    workflow_id: UUID
    compiler_version: str
    ir_digest: Fingerprint
    revision_digest: Fingerprint
    order: tuple[Key, ...]
    dependencies: dict[Key, tuple[Key, ...]]
    output_types: dict[Key, dict[str, str]]


class Validation(Contract):
    """只返回用于定位的编译错误。

    空错误列表仅代表静态校验无异常。
    """

    errors: tuple[Issue, ...] = ()


class Bound(Selection):
    """工作流版本与固定发布的双向引用。

    绑定命令只关联精确编译结果。
    """

    manifest_id: UUID
    ir_digest: Fingerprint


class Receipt(Bound):
    """通过 M04 发布和静态复核后的关联结果。

    不能用这个历史回执替代下一次执行授权。
    """

    workflow_id: UUID


class DebugRequest(Selection):
    """调试输入必须是受控对象引用。

    单步调试也不能通过请求提供执行器、审批结论或外发权限。
    """

    mode: Literal["validate", "mock", "real_debug"]
    fixture_id: UUID | None = None
    node_id: Key | None = None


class DebugGrant(Contract):
    """受信的隔离环境授权记录。

    外部模型的实际请求仍须通过 M03 二次授权和预算预留。
    """

    fixture_id: UUID
    request_digest: Fingerprint
    namespace: Literal["test", "debug"]
    budget_id: UUID | None = None
    egress_id: UUID | None = None


class DebugPlan(Contract):
    """只允许交由 M09 的隔离运行命令。

    水印、用途及禁止写入生产由服务端固定，不能用于发布验收。
    """

    workflow_id: UUID
    ir_digest: Fingerprint
    request: DebugRequest
    grant: DebugGrant | None = None
    watermark: Literal["VALIDATE_ONLY", "TEST_ONLY", "REAL_DEBUG"]
    production_write: Literal[False] = False
    external_write: Literal[False] = False
    release_evidence: Literal[False] = False


def debug_plan(
    ir: CompiledIR, catalog: NodeCatalog, request: DebugRequest, grant: DebugGrant | None = None
) -> DebugPlan:
    """限制运行范围并核验数据、预算、清单和调试环境。

    validate 不读取 fixture。其余模式必须显式指定已批准的输入引用。
    """
    request = DebugRequest.model_validate(request)
    # 即使许可摘要与请求匹配，调试也不能继承已损坏的编译结果或部署协议。
    if ir.semantic_digest != ir.graph.semantic_digest() or ir.node_digests != catalog.definitions(
        ir.graph
    ):
        raise DomainError(ErrorCode.VERSION_CONFLICT, "调试编译件与节点协议不一致")
    selected = [n for n in ir.graph.nodes if request.node_id in {None, n.node_id}]
    if not selected:
        raise DomainError(ErrorCode.FLOW_INVALID, "指定调试节点不存在")
    fingerprint = ir.fingerprint()
    if request.mode == "validate":
        if request.fixture_id or grant:
            raise DomainError(ErrorCode.FLOW_INVALID, "静态校验不接受调试输入")
        return DebugPlan(
            workflow_id=ir.workflow_id,
            ir_digest=fingerprint,
            request=request,
            watermark="VALIDATE_ONLY",
        )
    if (
        not grant
        or not grant.fixture_id.int
        or grant.fixture_id != request.fixture_id
        or grant.request_digest != digest([fingerprint, request.model_dump(mode="json")])
    ):
        raise DomainError(ErrorCode.ACL_DENIED, "缺少该调试请求及其输入的授权")
    for node in selected:
        spec = catalog.inspect(node, enabled=True)
        if spec.debug_policy != "isolated" or (
            spec.effect == "candidate_write" and node.type_key == "tool"
        ):
            raise DomainError(ErrorCode.ACL_DENIED, "节点仅可静态验证")
    if request.mode == "mock":
        if grant.namespace != "test" or grant.egress_id or grant.budget_id:
            raise DomainError(ErrorCode.ACL_DENIED, "仅测试环境允许离线调试")
    elif (
        grant.namespace != "debug"
        or grant.egress_id is None
        or not grant.egress_id.int
        or grant.budget_id is None
        or not grant.budget_id.int
    ):
        raise DomainError(ErrorCode.ACL_DENIED, "缺少调试环境预算或外发授权")
    return DebugPlan(
        workflow_id=ir.workflow_id,
        ir_digest=fingerprint,
        request=request,
        grant=grant,
        watermark="TEST_ONLY" if request.mode == "mock" else "REAL_DEBUG",
    )


def check_manifest(artifact: Artifact, manifest: ReleaseManifest, tenant: UUID) -> None:
    """审批对象必须覆盖当前编译件及所有声明依赖。

    依赖有效期与实时撤权由同事务的 M04 读取端负责。
    """
    now = datetime.now(UTC)
    start, end = manifest.approved_at, manifest.approval_expires_at
    # M04 受控审批入口要求明确到期时间。拒绝无时区或缺少任一时间的旧记录。
    if (
        not tenant.int
        or not manifest.manifest_id.int
        or not artifact.workflow_id.int
        or not artifact.revision_id.int
        or manifest.tenant_id != tenant
        or manifest.state != ReleaseState.PUBLISHED
        or not isinstance(manifest.approved_by, UUID)
        or not manifest.approved_by.int
        or not isinstance(start, datetime)
        or not isinstance(end, datetime)
        or start.utcoffset() is None
        or end.utcoffset() is None
        or not start <= now < end
        or manifest.compute_digest() != manifest.content_digest
        or manifest.approved_digest != manifest.content_digest
        or manifest.model_dump(mode="json", include=set(artifact.manifest())) != artifact.manifest()
    ):
        raise DomainError(ErrorCode.VERSION_CONFLICT, "发布清单与审批结果不符")


class WorkflowPublisher:
    """校验、编译和绑定工作流，不承担发布状态机。

    验证证据、动态依赖和调试许可均由可信组合根提供，无法获取时拒绝。
    """

    def __init__(
        self,
        registry: WorkflowRegistry,
        releases: ReleaseReader,
        *,
        compiler: Callable[[Connection], Compiler],
        dependencies: Callable[[Connection, CompiledIR], tuple[ManifestDependency, ...]],
        verified: Callable[[Connection, Artifact], bool],
        authorize_debug: Callable[[Connection, CompiledIR, DebugRequest], DebugGrant] | None = None,
    ):
        """同一请求的所有依赖必须共享主体。

        校验时再次比较目录，避免不同部署的同名执行器发生替换。
        """
        if releases.principal is not registry._access.principal:
            raise DomainError(ErrorCode.ACL_DENIED, "发布主体不符")
        self.registry = registry
        self.releases = releases
        self._compiler = compiler
        self._dependencies = dependencies
        self._verified = verified
        self._debug = authorize_debug

    def _compile(
        self, conn: Connection, workflow_id: UUID, revision_id: UUID
    ) -> tuple[Artifact, CompiledIR]:
        """复查固定图和节点权限，禁止使用旧编译结果代替。

        重新编译后再决定是否复用已保存的相同内容。
        """
        graph: StoredRevision = self.registry.read(conn, workflow_id, revision_id)
        compiler = self._compiler(conn)
        if compiler.catalog is not self.registry.catalog:
            raise DomainError(ErrorCode.VERSION_CONFLICT, "节点目录不一致")
        ir = compiler.compile(workflow_id, graph.revision)
        info = self.registry._definition(conn, workflow_id, False)
        deps = self._dependencies(conn, ir.model_copy(deep=True))
        if ir.permission_digests and not deps:
            raise DomainError(ErrorCode.ACL_DENIED, "缺少受控节点的发布依赖")
        return Artifact(
            workflow_id=workflow_id,
            revision_id=revision_id,
            version=graph.version,
            workflow_key=info.workflow_key,
            revision_digest=graph.semantic_digest,
            ir_digest=ir.fingerprint(),
            dependencies=deps,
        ), ir

    def validate(self, workflow_id: UUID, request: Selection) -> Validation:
        """返回首个可定位静态错误。

        对象访问失败仍由统一错误合同处理。
        """
        with self.registry.transaction("workflow.validate", workflow_id, Action.READ) as conn:
            try:
                self._compile(conn, workflow_id, request.revision_id)
            except InvalidFlow as exc:
                return Validation(errors=(exc.issue,))
            return Validation()

    def compile(self, workflow_id: UUID, request: Selection, key: str) -> Artifact:
        """保存编译内容并返回模板参数。

        受权版本变化需要新命令及新清单，不覆盖既有回执。
        """
        with self.registry._command(workflow_id, key, request, operation="workflow.compile") as (
            conn,
            result,
        ):
            artifact, ir = self._compile(conn, workflow_id, request.revision_id)
            if result and result != artifact.model_dump(mode="json"):
                raise DomainError(ErrorCode.VERSION_CONFLICT, "编译环境已变化")
            params = {
                **self.registry._params,
                "id": workflow_id,
                "revision": request.revision_id,
                "digest": artifact.ir_digest,
                "body": canonical(ir.model_dump(mode="json")),
            }
            conn.execute(
                text(
                    "INSERT INTO workflow_ir(tenant_id,project_id,workflow_id,"
                    "revision_id,digest,body,actor_id,trace_id) VALUES(:tenant,:project,:id,"
                    ":revision,:digest,CAST(:body AS jsonb),:actor,:trace) ON CONFLICT DO NOTHING"
                ),
                params,
            )
            self._stored(conn, artifact)
            result.update(artifact.model_dump(mode="json"))
            return artifact

    def _stored(self, conn: Connection, artifact: Artifact) -> CompiledIR:
        """按修订和完整指纹读取不可变编译件。

        规范化后再次核对，避免对象损坏影响已固定的运行。
        """
        body = conn.scalar(
            text(
                "SELECT body FROM workflow_ir WHERE tenant_id=:tenant "
                "AND project_id=:project AND workflow_id=:id AND revision_id=:revision "
                "AND digest=:digest FOR SHARE"
            ),
            {
                **self.registry._params,
                "id": artifact.workflow_id,
                "revision": artifact.revision_id,
                "digest": artifact.ir_digest,
            },
        )
        if body is None or digest(body) != artifact.ir_digest:
            raise DomainError(ErrorCode.VERSION_CONFLICT, "编译件不存在或已变化")
        return CompiledIR.model_validate(body)

    def compilation(self, workflow_id: UUID, revision_id: UUID) -> Compilation:
        """仅回读与当前授权及指定修订一致的已保存编译结构。

        重新解析实时授权得到预期摘要，查不到兼容记录时要求用户显式重新编译。
        本操作不固化编译件，也不创建任何调试任务。
        """
        with self.registry.transaction("workflow.compilation", workflow_id, Action.READ) as conn:
            artifact, _ = self._compile(conn, workflow_id, revision_id)
            ir = self._stored(conn, artifact)
            return Compilation(
                workflow_id=workflow_id,
                revision_id=revision_id,
                compiler_version=ir.compiler_version,
                ir_digest=artifact.ir_digest,
                revision_digest=artifact.revision_digest,
                order=ir.order,
                dependencies=ir.dependencies,
                output_types=ir.output_types,
            )

    def debug(self, workflow_id: UUID, request: DebugRequest) -> DebugPlan:
        """生成隔离调试计划，不直接提交任务。

        正式调试运行需交给 M09 按隔离上下文再次准入。
        """
        action = Action.READ if request.mode == "validate" else Action.EXECUTE
        with self.registry.transaction("workflow.debug", workflow_id, action) as conn:
            info = self.registry._definition(conn, workflow_id, False)
            self.registry._access.authorize(conn, workflow_id, action, str(info.row_version))
            _, ir = self._compile(conn, workflow_id, request.revision_id)
            grant = (
                self._debug(conn, ir.model_copy(deep=True), request.model_copy(deep=True))
                if request.mode != "validate" and self._debug
                else None
            )
            return debug_plan(ir, self.registry.catalog, request, grant)

    def bind(
        self, workflow_id: UUID, request: Bound, key: str, *, rollback: bool = False
    ) -> Receipt:
        """记录 M04 已完成 CAS 的当前发布，回滚要求已有对应历史记录。

        之前通过的清单必须重新检查适用性，审批和真实验证不能从请求读取。
        """
        op = "workflow.rollback" if rollback else "workflow.bind"
        with self.registry._command(
            workflow_id, key, request, operation=op, action=Action.ADMIN
        ) as (conn, result):
            artifact, _ = self._compile(conn, workflow_id, request.revision_id)
            manifest = self.releases.resolve_active("workflow", artifact.workflow_key, conn=conn)
            check_manifest(artifact, manifest, self.registry._access.principal.tenant_id)
            if (
                request.manifest_id != manifest.manifest_id
                or request.ir_digest != artifact.ir_digest
            ):
                raise DomainError(ErrorCode.VERSION_CONFLICT, "活跃清单与请求不符")
            self._stored(conn, artifact)
            if self._verified(conn, artifact) is not True:
                raise DomainError(ErrorCode.ACL_DENIED, "缺少同一版本的验证证据")
            if not rollback:
                conn.execute(
                    text(
                        "INSERT INTO workflow_release(tenant_id,project_id,workflow_id,"
                        "revision_id,digest,manifest_id,manifest_digest,actor_id,trace_id) VALUES("
                        ":tenant,:project,:id,:revision,:digest,:manifest,:content,:actor,:trace) "
                        "ON CONFLICT DO NOTHING"
                    ),
                    {
                        **self.registry._params,
                        "id": workflow_id,
                        "revision": request.revision_id,
                        "digest": request.ir_digest,
                        "manifest": request.manifest_id,
                        "content": manifest.content_digest,
                    },
                )
            self._association(conn, workflow_id, manifest, request)
            receipt = Receipt(workflow_id=workflow_id, **request.model_dump())
            result.update(receipt.model_dump(mode="json"))
            return receipt

    def _association(
        self, conn: Connection, workflow_id: UUID, manifest: ReleaseManifest, request: Bound
    ) -> None:
        """禁止使用从未绑定过的历史版本。

        跨项目、错绑及清单内容漂移统一拒绝。
        """
        registered = conn.scalar(
            text(
                "SELECT 1 FROM workflow_release WHERE tenant_id=:tenant "
                "AND project_id=:project AND workflow_id=:id AND revision_id=:revision "
                "AND digest=:digest AND manifest_id=:manifest "
                "AND manifest_digest=:content FOR SHARE"
            ),
            {
                **self.registry._params,
                "id": workflow_id,
                "revision": request.revision_id,
                "manifest": request.manifest_id,
                "digest": request.ir_digest,
                "content": manifest.content_digest,
            },
        )
        if not registered:
            raise DomainError(ErrorCode.VERSION_CONFLICT, "该工作流无对应的发布记录")

    def resolve(self, workflow_id: UUID, request: Bound, *, pinned: bool) -> CompiledIR:
        """新运行比对活跃清单，在途运行只核对已固定清单。

        调用方须从 M09 决定是否已有固定版本，不能从用户输入确定。
        """
        with self.registry.transaction("workflow.resolve", workflow_id, Action.EXECUTE) as conn:
            info = self.registry._definition(conn, workflow_id, False)
            manifest = (
                self.releases.resolve_published(request.manifest_id, conn=conn)
                if pinned
                else self.releases.resolve_active("workflow", info.workflow_key, conn=conn)
            )
            if manifest.manifest_id != request.manifest_id:
                raise DomainError(ErrorCode.VERSION_CONFLICT, "不是当前版本")
            self.registry._access.authorize(
                conn, workflow_id, Action.EXECUTE, str(info.row_version)
            )
            self.registry._access.authorize(
                conn, manifest.manifest_id, Action.EXECUTE, str(manifest.row_version)
            )
            self._association(conn, workflow_id, manifest, request)
            artifact, _ = self._compile(conn, workflow_id, request.revision_id)
            check_manifest(artifact, manifest, self.registry._access.principal.tenant_id)
            if request.ir_digest != artifact.ir_digest:
                raise DomainError(ErrorCode.VERSION_CONFLICT, "运行编译件已变化")
            return self._stored(conn, artifact)
