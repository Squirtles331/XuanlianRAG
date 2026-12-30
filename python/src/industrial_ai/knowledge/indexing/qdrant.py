"""Qdrant 派生向量的远程写入、受权检索、全量枚举、可见性抽查及按点清理。

主库负责授权、代际栅栏及发布。本适配器只发送数值向量和固定的引用字段，
不接收检索原文、模型配置或用户指定的集合名。没有删除或覆盖集合的入口。
"""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from itertools import batched
from math import isfinite
from uuid import UUID

from httpx import NetworkError, TimeoutException
from qdrant_client import QdrantClient, models
from qdrant_client.http.exceptions import ResponseHandlingException, UnexpectedResponse

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.knowledge.indexing.contracts import (
    EmbeddingSpace,
    IndexGeneration,
    IndexOrigin,
    PointPage,
    PointPayload,
    Vector,
    VectorPoint,
)

_METRICS = {
    "cosine": models.Distance.COSINE,
    "dot": models.Distance.DOT,
    "euclid": models.Distance.EUCLID,
    "manhattan": models.Distance.MANHATTAN,
}
_MAX_BATCH = 512
_DELETE_BATCH = 16
_FLOAT32_MAX = float.fromhex("0x1.fffffep127")


@contextmanager
def _remote(*, writing: bool = False, query: bool = False) -> Iterator[None]:
    """阻止依赖异常携带网络地址、凭据、向量或原始响应进入错误协议。

    写请求发送后没有明确回执时只能报告结果未知，交给主库对账。
    读取失败必须中断整个核验，不能解释为空集合。
    """
    try:
        yield
    except DomainError:
        raise
    except UnexpectedResponse as exc:
        if exc.status_code == 404:
            raise DomainError(ErrorCode.INDEX_NOT_READY, "向量集合尚未就绪") from None
        if exc.status_code == 429:
            raise DomainError(ErrorCode.RATE_LIMIT, "向量服务限流") from None
        if exc.status_code in (400, 401, 403, 422) or (
            query and exc.status_code not in (408, 500, 502, 503, 504)
        ):
            raise DomainError(
                ErrorCode.DEPENDENCY_UNAVAILABLE, "向量服务拒绝请求", retryable=False
            ) from None
        raise _unavailable(writing) from None
    except Exception as exc:
        # REST 和 gRPC 抛出的底层异常类型不同，均不得向上暴露服务返回内容。
        # 查询结果可能被用于降级决策。解析失败、未知传输错误或权限异常不能
        # 冒充暂时离线，只有明确的网络中断或超时才允许走已批准的备选路径。
        cause = exc.source if isinstance(exc, ResponseHandlingException) else exc
        if query and not isinstance(
            cause, (NetworkError, TimeoutException, TimeoutError, ConnectionError)
        ):
            raise DomainError(ErrorCode.RECOVERY_REQUIRED, "向量查询回执无法确认") from None
        raise _unavailable(writing) from None


def _unavailable(writing: bool) -> DomainError:
    """按远程操作是否产生副作用区分恢复方式。

    超时不意味着写入失败，不能用读取重试策略无条件重发。
    """
    if writing:
        return DomainError(ErrorCode.EFFECT_UNKNOWN, "向量写入结果待对账")
    return DomainError(ErrorCode.DEPENDENCY_UNAVAILABLE, "向量服务不可用")


def _collection(space: EmbeddingSpace) -> str:
    """按已绑定安全域和模型修订的空间标识选择唯一集合。

    不允许切换到同维度的其他集合，也不把信任边界交给请求参数。
    """
    return f"m15_{space.space_id.hex}"


def _distance(space: EmbeddingSpace) -> models.Distance:
    """将空间的固定距离度量映射到远程枚举。

    不提供默认度量，创建和回读核验使用完全相同的配置。
    """
    distance = _METRICS.get(space.metric)
    if distance is None:
        raise DomainError(ErrorCode.EMBED_SPACE_MISMATCH, "未支持的向量距离")
    return distance


def _generation(generation_id: UUID) -> models.FieldCondition:
    """构建精确的代际过滤条件。

    写入和读取均使用带连字符的 UUID 小写文本。
    """
    return models.FieldCondition(
        key="generation_id", match=models.MatchValue(value=str(generation_id))
    )


def _search_filter(
    space: EmbeddingSpace, generations: tuple[IndexGeneration, ...]
) -> models.Filter:
    """仅允许查询同一租户、项目和向量空间的已核验代际。

    每个授权原版独立构成一组必须同时成立的条件，再在组间取并集。
    拆成各字段的独立白名单会错误地放行其他文档和集合的组合。
    """
    if not isinstance(generations, tuple) or not 1 <= len(generations) <= 64:
        raise DomainError(ErrorCode.ACL_DENIED, "无有效的检索范围")
    branches: list[models.Condition] = []
    versions: set[UUID] = set()
    identifiers: set[UUID] = set()
    for generation in generations:
        if (
            not isinstance(generation, IndexGeneration)
            or generation.state != "VERIFIED"
            or generation.verification_ref is None
            or generation.actual_count != generation.expected_count
        ):
            raise DomainError(ErrorCode.INDEX_NOT_READY, "检索代际尚未核验")
        if generation.space_id != space.space_id:
            raise DomainError(ErrorCode.EMBED_SPACE_MISMATCH, "检索代际不属于目标空间")
        if (
            generation.tenant_id != generations[0].tenant_id
            or generation.project_id != generations[0].project_id
        ):
            raise DomainError(ErrorCode.ACL_DENIED, "检索范围跨越授权域")
        if generation.version_id in versions or generation.generation_id in identifiers:
            raise DomainError(ErrorCode.VERSION_CONFLICT, "检索原版或代际重复")
        versions.add(generation.version_id)
        identifiers.add(generation.generation_id)
        fields = generation.model_dump(
            mode="json", include={*IndexOrigin.model_fields, "generation_id", "space_id"}
        )
        fields["security_domain"] = str(space.security_domain)
        conditions: list[models.Condition] = [
            models.FieldCondition(key=key, match=models.MatchValue(value=value))
            for key, value in fields.items()
        ]
        branches.append(models.Filter(must=conditions))
    return models.Filter(should=branches)


def _finite_float32(value: object) -> bool:
    """只接受单精度范围内的普通数值。

    排除布尔值、字符串和嵌套向量，先比较范围以免超大整数在浮点转换时溢出。
    """
    if isinstance(value, bool) or not isinstance(value, int | float):
        return False
    return abs(value) <= _FLOAT32_MAX and isfinite(value)


def _search_vector(space: EmbeddingSpace, vector: Vector) -> list[float]:
    """在发送前拒绝错误维数、非有限数、越界分量及无方向的余弦查询。

    只交付已经通过受权网关返回的数值。最小单精度正值为二的负一百四十九次方，
    绝对值不超过其一半的分量舍入后均为零。
    """
    if (
        not isinstance(vector, tuple)
        or len(vector) != space.dimensions
        or not all(_finite_float32(value) for value in vector)
        or (space.metric == "cosine" and not any(abs(value) > 2**-150 for value in vector))
    ):
        raise DomainError(ErrorCode.EMBED_SPACE_MISMATCH, "查询向量与空间不符")
    return [float(value) for value in vector]


def _validate(space: EmbeddingSpace, point: VectorPoint) -> None:
    """核对目标空间、安全域和单个稠密向量的形状。

    不允许空余弦向量或非有限分量进入近邻运算或被当作有效回读。
    """
    if point.point_id != point.payload.point_id:
        raise DomainError(ErrorCode.VERSION_CONFLICT, "点号与切片代际不一致")
    if (
        point.payload.space_id != space.space_id
        or point.payload.security_domain != space.security_domain
        or len(point.vector) != space.dimensions
        or not all(isfinite(x) for x in point.vector)
        or (space.metric == "cosine" and not any(point.vector))
    ):
        raise DomainError(ErrorCode.EMBED_SPACE_MISMATCH, "向量不属于目标空间")


def _validate_batch(space: EmbeddingSpace, points: tuple[VectorPoint, ...]) -> None:
    """在第一次远程写入前核验整批来源，拒绝混入其他授权范围。

    写入和删除共用同一约束。点号必须在本批中唯一，且绑定同一个原版和代际。
    """
    if not 1 <= len(points) <= _MAX_BATCH:
        raise DomainError(ErrorCode.DOC_LIMIT, "向量批量大小无效")
    first = points[0].payload
    seen: set[UUID] = set()
    for point in points:
        _validate(space, point)
        p = point.payload
        if (
            p.generation_id != first.generation_id
            or p.tenant_id != first.tenant_id
            or p.project_id != first.project_id
            or p.knowledge_space_id != first.knowledge_space_id
            or p.document_id != first.document_id
            or p.version_id != first.version_id
            or p.chunk_set_id != first.chunk_set_id
            or p.classification != first.classification
            or point.point_id in seen
        ):
            raise DomainError(ErrorCode.VERSION_CONFLICT, "投影变更批次不一致")
        seen.add(point.point_id)


def _delete_filter(points: tuple[VectorPoint, ...]) -> models.Filter:
    """要求每个点号与该点自己的完整载荷同时匹配。

    不能将点号和摘要各自拼成独立的候选列表，否则两点交换标签后仍会满足条件。
    外层另限点号和代际，避免因空条件误选整个集合。
    """
    if not 1 <= len(points) <= _DELETE_BATCH:
        raise DomainError(ErrorCode.DOC_LIMIT, "向量删除批次大小无效")
    branches: list[models.Condition] = []
    for point in points:
        fields = point.payload.model_dump(mode="json", include=set(PointPayload.model_fields))
        conditions: list[models.Condition] = [models.HasIdCondition(has_id=[str(point.point_id)])]
        conditions.extend(
            models.FieldCondition(key=key, match=models.MatchValue(value=value))
            for key, value in fields.items()
        )
        branches.append(models.Filter(must=conditions))
    return models.Filter(
        must=[
            _generation(points[0].payload.generation_id),
            models.HasIdCondition(has_id=[str(p.point_id) for p in points]),
            models.Filter(should=branches),
        ]
    )


def _uuid(value: object) -> UUID:
    """只接受 UUID 点号和分页位置。

    数字编号的外来点可能是孤儿，不能过滤后继续宣称代际完整。
    """
    if isinstance(value, UUID):
        return value
    if isinstance(value, str):
        try:
            return UUID(value)
        except ValueError:
            pass
    raise DomainError(ErrorCode.RECOVERY_REQUIRED, "向量点或游标标识异常")


def _decode(
    space: EmbeddingSpace, generation_id: UUID | None, row: models.Record | models.ScoredPoint
) -> VectorPoint:
    """将不可信的投影回读严格转换为代际对账记录。

    拒绝具名、多向量、缺失载荷及与过滤条件不符的结果。任一条无效都
    必须中止核验，不能跳过无法辨认的记录或把它当作上游缺失。
    """
    if not isinstance(row.vector, list) or not isinstance(row.payload, dict):
        raise DomainError(ErrorCode.RECOVERY_REQUIRED, "向量投影记录不完整")
    try:
        point = VectorPoint.model_validate(
            {
                "point_id": _uuid(row.id),
                "payload": PointPayload.model_validate(row.payload),
                "vector": tuple(row.vector),
            }
        )
    except (TypeError, ValueError, OverflowError):
        raise DomainError(ErrorCode.RECOVERY_REQUIRED, "向量投影记录无效") from None
    if generation_id is not None and point.payload.generation_id != generation_id:
        raise DomainError(ErrorCode.RECOVERY_REQUIRED, "向量投影代际不一致")
    _validate(space, point)
    return point


class QdrantProjection:
    """远程 Qdrant 端口，连接和密钥由受信装配层管理。

    所有写入都必须由主库代际锁保护。写成功回执和查询抽查均不能替代
    主库与投影的全量对账，也不具有任何发布授权含义。
    """

    def __init__(self, client: QdrantClient, *, timeout: int = 15) -> None:
        """绑定已配置的远程客户端及单次操作超时。

        客户端自身须配置连接和元数据请求超时。本端口拒绝内存、文件
        模式和云端隐式推理，始终使用网关已返回的纯数值向量。
        """
        if type(timeout) is not int or not 1 <= timeout <= 600:
            raise DomainError(ErrorCode.MODEL_SCHEMA_INVALID, "向量服务超时配置无效")
        if not isinstance(client, QdrantClient) or client.cloud_inference:
            raise DomainError(ErrorCode.DEPENDENCY_UNAVAILABLE, "需要专用远程向量客户端")
        # 公共 HTTP 属性仅远程客户端支持，访问该属性不发送请求，也不读取密钥。
        try:
            _ = client.http
        except NotImplementedError:
            raise DomainError(ErrorCode.DEPENDENCY_UNAVAILABLE, "禁止本地向量库") from None
        self._client = client
        self._timeout = timeout

    def exists(self, space: EmbeddingSpace) -> bool:
        """仅在远端明确报告集合不存在时返回假。

        存在则回读实际配置。读错、查询期间集合消失或空间冲突均中断清理，
        不能凭异常生成空集合证明。
        """
        with _remote():
            present = self._client.collection_exists(_collection(space))
        if present is False:
            return False
        if present is not True:
            raise DomainError(ErrorCode.RECOVERY_REQUIRED, "向量集合存在性回执无效")
        self.check_space(space)
        return True

    def ensure(self, space: EmbeddingSpace) -> None:
        """建立或核验空间的单一稠密向量配置。

        并发创建或回执丢失后只尝试回读配置。不销毁旧集合，不隐式修正
        维度、距离或精度，不认可与计算向量不兼容的配置。
        """
        if self.exists(space):
            return
        distance = _distance(space)
        try:
            with _remote(writing=True):
                self._client.create_collection(
                    collection_name=_collection(space),
                    vectors_config=models.VectorParams(size=space.dimensions, distance=distance),
                    timeout=self._timeout,
                )
        except DomainError:
            # 并发创建冲突或写回执丢失后，仍要求集合存在且配置一致。
            if not self.exists(space):
                raise
            return
        self.check_space(space)

    def check_space(self, space: EmbeddingSpace, *, query: bool = False) -> None:
        """只读回查目标集合，要求与登记的稠密向量配置完全匹配。

        核验期间集合丢失必须直接失败，禁止新建空集合掩盖投影丢失。
        """
        distance = _distance(space)
        with _remote(query=query):
            config = self._client.get_collection(_collection(space)).config.params.vectors
        if (
            not isinstance(config, models.VectorParams)
            or config.size != space.dimensions
            or config.distance != distance
            or config.multivector_config is not None
            or config.datatype not in (None, models.Datatype.FLOAT32)
        ):
            raise DomainError(ErrorCode.EMBED_SPACE_MISMATCH, "向量集合配置冲突")

    def upsert(self, space: EmbeddingSpace, points: tuple[VectorPoint, ...]) -> None:
        """按稳定点号强顺序写入同一代际的一批子片。

        先验证整批范围，再发送一次请求。仅明确完成才允许登记回执，
        返回已接收或等待超时均交由上游对账。
        """
        _validate_batch(space, points)
        rows: list[models.PointStruct] = []
        for point in points:
            p = point.payload
            rows.append(
                models.PointStruct(
                    id=str(point.point_id),
                    vector=list(point.vector),
                    # 只映射正式索引字段，避免扩展对象中的正文或调试信息被一并投递。
                    payload=p.model_dump(mode="json", include=set(PointPayload.model_fields)),
                )
            )
        with _remote(writing=True):
            result = self._client.upsert(
                collection_name=_collection(space),
                points=rows,
                wait=True,
                ordering=models.WriteOrdering.STRONG,
                timeout=self._timeout,
            )
            if result.status != models.UpdateStatus.COMPLETED:
                raise _unavailable(True)

    def search(
        self,
        space: EmbeddingSpace,
        generations: tuple[IndexGeneration, ...],
        vector: Vector,
        *,
        limit: int,
    ) -> tuple[tuple[VectorPoint, float], ...]:
        """在主库已授权且固定的原版集合中召回稠密候选，保留远端原始分值。

        查询前强制作用域过滤，返回后独立核对每个点的完整范围。调用方还须
        在交付证据前回查主库当前权限、发布绑定、切片摘要及向量回执。
        """
        if type(limit) is not int or not 1 <= limit <= 40:
            raise DomainError(ErrorCode.DOC_LIMIT, "稠密召回数量无效")
        scope = _search_filter(space, generations)
        query = _search_vector(space, vector)
        self.check_space(space, query=True)
        with _remote(query=True):
            response = self._client.query_points(
                collection_name=_collection(space),
                query=query,
                query_filter=scope,
                limit=limit,
                with_payload=True,
                with_vectors=True,
                consistency=models.ReadConsistencyType.ALL,
                timeout=self._timeout,
            )
        rows = getattr(response, "points", None)
        if not isinstance(rows, list) or len(rows) > limit:
            raise DomainError(ErrorCode.RECOVERY_REQUIRED, "稠密召回数量异常")
        allowed = {g.generation_id: g for g in generations}
        seen: set[UUID] = set()
        hits: list[tuple[VectorPoint, float]] = []
        distance = space.metric in ("euclid", "manhattan")
        for row in rows:
            if (
                not isinstance(row, models.ScoredPoint)
                or not _finite_float32(row.score)
                or (distance and row.score < 0)
                # 余弦归一化和点积均采用单精度，边界附近保留舍入余量。
                or (space.metric == "cosine" and abs(row.score) > 1.0001)
            ):
                raise DomainError(ErrorCode.RECOVERY_REQUIRED, "稠密检索分值无效")
            if (
                not isinstance(row.vector, list)
                or len(row.vector) != space.dimensions
                or not all(_finite_float32(value) for value in row.vector)
            ):
                raise DomainError(ErrorCode.RECOVERY_REQUIRED, "稠密检索向量无效")
            point = _decode(space, None, row)
            item = point.payload
            generation = allowed.get(item.generation_id)
            if generation is None or any(
                getattr(item, field) != getattr(generation, field)
                for field in IndexOrigin.model_fields
            ):
                raise DomainError(ErrorCode.ACL_DENIED, "召回点超出授权范围")
            if point.point_id in seen or item.ordinal > generation.expected_count:
                raise DomainError(ErrorCode.RECOVERY_REQUIRED, "召回点重复或超出来源范围")
            seen.add(point.point_id)
            hits.append((point, row.score))
        # 欧氏和曼哈顿距离越小越好，其余为相似度。只调整排序方向，
        # 原始值留给融合轨迹；同分时按子片编号稳定排序。
        hits.sort(
            key=lambda hit: (
                hit[1] if distance else -hit[1],
                hit[0].payload.chunk_id,
                hit[0].point_id,
            )
        )
        return tuple(hits)

    def lookup(self, space: EmbeddingSpace, point_ids: tuple[UUID, ...]) -> dict[UUID, VectorPoint]:
        """按给定点号回读真实向量和完整标签，不按期望代际预过滤。

        调用方需将每条实际记录与主库范围、摘要及代际比对。错域、伪造点号、
        多余或重复回执一律阻断，只有正常响应未返回的点才能作为缺失候选。
        """
        if not point_ids:
            return {}
        # 数量上限同时约束高维空间的内存占用，不能只按点数估算响应规模。
        if len(point_ids) > _MAX_BATCH or len(point_ids) * space.dimensions > 1048576:
            raise DomainError(ErrorCode.DOC_LIMIT, "向量回读批次过大")
        if any(not isinstance(key, UUID) for key in point_ids):
            raise DomainError(ErrorCode.MODEL_SCHEMA_INVALID, "向量回读点号无效")
        requested = set(point_ids)
        if len(requested) != len(point_ids):
            raise DomainError(ErrorCode.VERSION_CONFLICT, "向量回读点号重复")
        self.check_space(space)
        found: dict[UUID, VectorPoint] = {}
        with _remote():
            rows = self._client.retrieve(
                collection_name=_collection(space),
                ids=[str(key) for key in point_ids],
                with_payload=True,
                with_vectors=True,
                consistency=models.ReadConsistencyType.ALL,
                timeout=self._timeout,
            )
            if not isinstance(rows, list) or len(rows) > len(point_ids):
                raise DomainError(ErrorCode.RECOVERY_REQUIRED, "向量回读结果异常")
            for row in rows:
                point = _decode(space, None, row)
                if point.point_id not in requested or point.point_id in found:
                    raise DomainError(ErrorCode.RECOVERY_REQUIRED, "向量回读点号异常")
                found[point.point_id] = point
        return found

    def delete_points(
        self,
        space: EmbeddingSpace,
        generation_id: UUID,
        points: tuple[VectorPoint, ...],
        *,
        checkpoint: Callable[[], None],
    ) -> None:
        """在主库锁和回源确认下，条件删除审批范围内的目标快照。

        输入须为目标端实际回读的点，余弦向量已归一化。调用方负责在持锁期间
        核实墓碑或孤儿处置依据。远端没有跨批事务，部分完成可用相同快照重放。
        """
        _validate_batch(space, points)
        if points[0].payload.generation_id != generation_id:
            raise DomainError(ErrorCode.VERSION_CONFLICT, "清理目标不属于指定代际")
        for batch in batched(points, _DELETE_BATCH, strict=False):
            checkpoint()
            keys = tuple(point.point_id for point in batch)
            existing = self.lookup(space, keys)
            # 已消失的点无需再次删除。相同点号的向量或标签若已变化，
            # 必须重新回源，不能沿用先前的孤儿认定或本次传入的旧快照。
            pending = tuple(point for point in batch if point.point_id in existing)
            if not pending:
                continue
            if any(existing[point.point_id] != point for point in pending):
                raise DomainError(ErrorCode.STALE_FENCE, "待清理的向量快照已变化")
            # 目标条件约束点号与全部载荷。向量分量本身无法用该过滤器做 CAS，
            # 因此同一代际的写入与删除仍须由主库串行化，禁止绕过锁直接操作。
            checkpoint()
            with _remote(writing=True):
                result = self._client.delete(
                    collection_name=_collection(space),
                    points_selector=models.FilterSelector(filter=_delete_filter(pending)),
                    wait=True,
                    ordering=models.WriteOrdering.STRONG,
                    timeout=self._timeout,
                )
                if result.status != models.UpdateStatus.COMPLETED:
                    raise _unavailable(True)
            # 完成回执不包含匹配行数。按原始点号复查，不能用删除条件复查，
            # 否则写入期间标签变化的点会被误报为已删除。
            if self.lookup(space, keys):
                raise DomainError(ErrorCode.RECOVERY_REQUIRED, "清理后仍有向量点，需重新对账")

    def scroll(
        self, space: EmbeddingSpace, generation_id: UUID, cursor: UUID | None, limit: int
    ) -> PointPage:
        """按服务端返回的下一点号独立推进投影游标。

        只按代际枚举，不能加入预期子片列表或已知标签过滤，否则同代孤儿和
        错域记录会被漏掉。游标表示下一页首条，不能自行递增或替换为本页末条。
        """
        if type(limit) is not int or not 1 <= limit <= _MAX_BATCH:
            raise DomainError(ErrorCode.MODEL_SCHEMA_INVALID, "向量分页大小无效")
        with _remote():
            records, offset = self._client.scroll(
                collection_name=_collection(space),
                scroll_filter=models.Filter(must=[_generation(generation_id)]),
                offset=str(cursor) if cursor is not None else None,
                limit=limit,
                with_payload=True,
                with_vectors=True,
                consistency=models.ReadConsistencyType.ALL,
                timeout=self._timeout,
            )
        next_cursor = _uuid(offset) if offset is not None else None
        if len(records) > limit or (not records and next_cursor is not None):
            raise DomainError(ErrorCode.RECOVERY_REQUIRED, "向量分页回执异常")
        points = tuple(_decode(space, generation_id, row) for row in records)
        previous: UUID | None = None
        for point in points:
            if (cursor is not None and point.point_id < cursor) or (
                previous is not None and point.point_id <= previous
            ):
                raise DomainError(ErrorCode.RECOVERY_REQUIRED, "向量分页顺序异常")
            previous = point.point_id
        if next_cursor is not None and previous is not None and next_cursor <= previous:
            raise DomainError(ErrorCode.RECOVERY_REQUIRED, "向量分页游标未推进")
        return PointPage(points=points, next_cursor=next_cursor)

    def probe(self, space: EmbeddingSpace, point: VectorPoint) -> bool:
        """以真实查询路径抽查一个指定代际和点号的可见性。

        使用精确搜索排除近似召回波动，逐项比对点号及全部来源标签。
        无结果时返回不可见。服务失败由异常表达，禁止作为空结果放行。
        """
        _validate(space, point)
        generation = point.payload.generation_id
        with _remote():
            matches = self._client.query_points(
                collection_name=_collection(space),
                query=list(point.vector),
                query_filter=models.Filter(
                    must=[
                        _generation(generation),
                        models.HasIdCondition(has_id=[str(point.point_id)]),
                    ]
                ),
                search_params=models.SearchParams(exact=True),
                limit=1,
                with_payload=True,
                with_vectors=True,
                consistency=models.ReadConsistencyType.ALL,
                timeout=self._timeout,
            ).points
        if len(matches) != 1 or not isfinite(matches[0].score):
            return False
        found = _decode(space, generation, matches[0])
        return found.point_id == point.point_id and found.payload == point.payload
