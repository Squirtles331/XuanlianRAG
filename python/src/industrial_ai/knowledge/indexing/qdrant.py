"""Qdrant 派生向量的远程写入、全量枚举与可见性抽查。

主库负责授权、代际栅栏及发布。本适配器只发送数值向量和固定的引用字段，
不接收检索原文、模型配置或用户指定的集合名。没有删除或覆盖集合的入口。
"""

from collections.abc import Iterator
from contextlib import contextmanager
from math import isfinite
from uuid import UUID

from qdrant_client import QdrantClient, models
from qdrant_client.http.exceptions import UnexpectedResponse

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.knowledge.indexing.contracts import (
    EmbeddingSpace,
    PointPage,
    PointPayload,
    VectorPoint,
)

_METRICS = {
    "cosine": models.Distance.COSINE,
    "dot": models.Distance.DOT,
    "euclid": models.Distance.EUCLID,
    "manhattan": models.Distance.MANHATTAN,
}
_MAX_BATCH = 512


@contextmanager
def _remote(*, writing: bool = False) -> Iterator[None]:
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
        if exc.status_code in (400, 401, 403, 422):
            raise DomainError(
                ErrorCode.DEPENDENCY_UNAVAILABLE, "向量服务拒绝请求", retryable=False
            ) from None
        raise _unavailable(writing) from None
    except Exception:
        # REST 和 gRPC 抛出的底层异常类型不同，均不得向上暴露服务返回内容。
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
    space: EmbeddingSpace, generation_id: UUID, row: models.Record | models.ScoredPoint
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
    if point.payload.generation_id != generation_id:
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

    def ensure(self, space: EmbeddingSpace) -> None:
        """建立或核验空间的单一稠密向量配置。

        并发创建或回执丢失后只尝试回读配置。不销毁旧集合，不隐式修正
        维度、距离或精度，不认可与计算向量不兼容的配置。
        """
        name = _collection(space)
        distance = _distance(space)
        with _remote():
            exists = self._client.collection_exists(name)
        if not exists:
            try:
                with _remote(writing=True):
                    self._client.create_collection(
                        collection_name=name,
                        vectors_config=models.VectorParams(
                            size=space.dimensions, distance=distance
                        ),
                        timeout=self._timeout,
                    )
            except DomainError:
                # 不把并发创建冲突当作成功。必须确实存在且下方配置回读通过。
                with _remote():
                    if not self._client.collection_exists(name):
                        raise
        self.check_space(space)

    def check_space(self, space: EmbeddingSpace) -> None:
        """只读回查目标集合，要求与登记的稠密向量配置完全匹配。

        核验期间集合丢失必须直接失败，禁止新建空集合掩盖投影丢失。
        """
        distance = _distance(space)
        with _remote():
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
        if not 1 <= len(points) <= _MAX_BATCH:
            raise DomainError(ErrorCode.DOC_LIMIT, "向量批量大小无效")
        first = points[0].payload
        seen: set[UUID] = set()
        rows: list[models.PointStruct] = []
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
                raise DomainError(ErrorCode.VERSION_CONFLICT, "投影写入批次不一致")
            seen.add(point.point_id)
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
