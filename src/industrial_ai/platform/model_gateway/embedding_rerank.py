"""M03 Embedding / Reranker 外部 API 适配（WP-017）。

冻结口径（M03-R01/R02、05、08）：两类外部 API 适配、向量空间 meta、维数、
批量、重排校验；不得本地模型或不同空间隐式替换，费用可追。

本模块提供两个能力级外部 API 适配器（EmbeddingApiAdapter /
RerankerApiAdapter）与协议-能力端点分派表：

- 协议分派不写死单一路径：按 (ProviderProtocol, ModelKind) 查显式映射表，
  未知组合 fail-closed（不臆造协议、不回落本地模型）；当前冻结协议仅
  ``openai-compatible``（Embedding ``/embeddings``、Reranker ``/rerank``）。
- Embedding 请求形态：单条字符串或非空字符串列表；发送前校验批量上限、
  可选 ``dimensions`` 参数与画像一致、``encoding_format`` 仅支持 float；
  响应 ``data[].index`` 必须唯一覆盖 [0, 输入条数) 并按 index 恢复输入原顺序，
  向量条数/维度/有限值逐项校验（异常抛 GatewayError，可诊断）。
- Reranker 请求形态：非空 query + 非空字符串 documents (+ top_n/可选参数)；
  top_n 只能为 [1, document_count] 的整数；响应 results[].index 唯一且在
  [0, doc_count)、score 为有限数值（兼容 relevance_score 别名）、结果数量
  等于 min(top_n, doc_count)（未指定 top_n 时为 doc_count）；空结果/缺失/
  重复/越界/非数值一律拒绝——绝不返回未经验证的重排分数。
- 错误信息只含脱敏诊断（类型/计数/边界），不含 input/query/documents 原文。

HTTP 传输仍在 adapter.HttpxProviderAdapter；治理（M01）、预算（M02）、
结算/审计编排在 gateway.ModelGateway。本模块只依赖契约对象。
"""
import math
from typing import Any, cast
from uuid import UUID

from industrial_ai.contracts.errors import ErrorCode, ErrorDetail
from industrial_ai.platform.model_gateway.contracts import (
    EmbeddingSpaceMeta,
    GatewayError,
    ModelKind,
    ModelProfile,
    ProviderProtocol,
)

# 会话类能力（chat/judge/vlm/ocr）在 OpenAI 兼容协议下共用 chat 路径。
_CHAT_KINDS = frozenset(
    {ModelKind.CHAT, ModelKind.JUDGE, ModelKind.VLM, ModelKind.OCR}
)

# 协议 → 能力 → 端点路径的显式分派表（未知组合 fail-closed，不写死单一分支）。
_ENDPOINTS: dict[ProviderProtocol, dict[ModelKind, str]] = {
    ProviderProtocol.OPENAI_COMPATIBLE: {
        **{kind: "/chat/completions" for kind in _CHAT_KINDS},
        ModelKind.EMBEDDING: "/embeddings",
        ModelKind.RERANKER: "/rerank",
    }
}

# 各能力允许透传到提供商的请求参数（model 由画像强制注入，不在白名单中）。
_EMBEDDING_ALLOWED_PARAMS = frozenset(
    {"input", "dimensions", "encoding_format", "user"}
)
_RERANK_ALLOWED_PARAMS = frozenset(
    {
        "query",
        "documents",
        "top_n",
        "return_documents",
        "instruction",
        "max_chunks_per_doc",
        "rank_fields",
    }
)


def resolve_endpoint_path(
    protocol: ProviderProtocol,
    kind: ModelKind,
    correlation_id: UUID | None = None,
) -> str:
    """按协议与能力查表解析外部 API 端点路径（未知组合 fail-closed）。

    参数:
        protocol: 提供商协议（冻结枚举，仅 openai-compatible）。
        kind: 模型能力类型。
        correlation_id: 关联 ID（错误贯穿）。

    返回:
        str: 相对端点路径（如 /embeddings、/rerank、/chat/completions）。

    异常:
        GatewayError: PROVIDER_UNAVAILABLE——协议/能力组合无适配器。
    """
    by_kind = _ENDPOINTS.get(protocol)
    path = by_kind.get(kind) if by_kind is not None else None
    if path is None:
        protocol_value = getattr(protocol, "value", str(protocol))
        kind_value = getattr(kind, "value", str(kind))
        raise GatewayError(
            ErrorCode.PROVIDER_UNAVAILABLE,
            "提供商协议/能力组合无适配器",
            correlation_id,
            details=[
                ErrorDetail(
                    type="unsupported_protocol",
                    message=f"{protocol_value}:{kind_value}",
                )
            ],
            retryable=False,
        )
    return path


def _invalid_request(
    message: str, detail_type: str, detail_message: str, correlation_id: UUID | None
) -> GatewayError:
    """构造发送前请求形态错误（脱敏、可诊断、不可重试）。

    参数:
        message: 脱敏错误消息。
        detail_type: 明细类型（如 input/query/documents/top_n）。
        detail_message: 明细说明（不含原文）。
        correlation_id: 关联 ID。

    返回:
        GatewayError: PROVIDER_UNAVAILABLE（invalid_request）。
    """
    return GatewayError(
        ErrorCode.PROVIDER_UNAVAILABLE,
        message,
        correlation_id,
        details=[ErrorDetail(type=detail_type, message=detail_message)],
        retryable=False,
    )


def _is_number(value: Any) -> bool:
    """判断是否为有限数值（拒绝 bool：bool 是 int 子类，不能冒充向量/分数）。

    参数:
        value: 待判定值。

    返回:
        bool: 为 int/float 且有限时为 True。
    """
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    return math.isfinite(float(value))


class EmbeddingApiAdapter:
    """Embedding 外部 API 适配器（OpenAI 兼容 /embeddings，WP-017）。

    职责：请求 input 形态/批量/dimensions 参数校验、请求载荷整形、响应
    data[].embedding 与 index 对齐/原始顺序恢复、向量条数/维度/有限值校验。
    """

    kind = ModelKind.EMBEDDING
    protocol = ProviderProtocol.OPENAI_COMPATIBLE
    endpoint_path = "/embeddings"

    def validate_request(
        self,
        payload: dict[str, Any],
        profile: ModelProfile,
        correlation_id: UUID | None = None,
    ) -> int:
        """校验 Embedding 请求形态并返回期望向量条数（单条=1）。

        参数:
            payload: 请求载荷（含 input 及可选 dimensions/encoding_format）。
            profile: 当前画像（维度/批量上限）。
            correlation_id: 关联 ID。

        返回:
            int: 期望响应向量条数（单条字符串=1，批量=len(input)）。

        异常:
            GatewayError: PROVIDER_UNAVAILABLE——input 缺失/类型非法/空串/
                空列表/元素非字符串；dimensions 与画像不一致；
                encoding_format 非 float；DOC_LIMIT——批量超上限。
        """
        value = payload.get("input")
        if isinstance(value, str):
            if not value.strip():
                raise _invalid_request(
                    "Embedding 请求 input 不得为空串", "input", "empty", correlation_id
                )
            count = 1
        elif isinstance(value, list):
            if not value:
                raise _invalid_request(
                    "Embedding 请求 input 列表不得为空", "input", "empty_list", correlation_id
                )
            for item in value:
                if not isinstance(item, str) or not item.strip():
                    raise _invalid_request(
                        "Embedding 批量 input 元素必须为非空字符串",
                        "input",
                        "item_type",
                        correlation_id,
                    )
            count = len(value)
        else:
            raise _invalid_request(
                "Embedding 请求缺少合法 input（字符串或字符串列表）",
                "input",
                "missing_or_type",
                correlation_id,
            )
        if count > profile.effective_batch_limit:
            raise GatewayError(
                ErrorCode.DOC_LIMIT,
                "Embedding 批量超上限",
                correlation_id,
                details=[
                    ErrorDetail(
                        type="batch_limit",
                        message=f"limit={profile.effective_batch_limit}",
                    )
                ],
                retryable=False,
            )
        dimensions = payload.get("dimensions")
        if dimensions is not None and (
            isinstance(dimensions, bool)
            or not isinstance(dimensions, int)
            or dimensions != profile.embedding_dimensions
        ):
            raise _invalid_request(
                "Embedding dimensions 参数与画像维度不一致",
                "dimensions",
                "mismatch",
                correlation_id,
            )
        encoding_format = payload.get("encoding_format")
        if encoding_format is not None and encoding_format != "float":
            raise _invalid_request(
                "Embedding 仅支持 float 编码响应",
                "encoding_format",
                "unsupported",
                correlation_id,
            )
        return count

    def build_payload(
        self, payload: dict[str, Any], profile: ModelProfile
    ) -> dict[str, Any]:
        """构造 Embedding 外部请求载荷（白名单参数 + 画像强制 model）。

        参数:
            payload: 已校验的模型请求载荷。
            profile: 当前画像。

        返回:
            dict: 发往 /embeddings 的 JSON 载荷（不含端点/密钥）。
        """
        shaped = {
            key: value
            for key, value in payload.items()
            if key in _EMBEDDING_ALLOWED_PARAMS
        }
        shaped["model"] = profile.external_model_id or profile.model
        return shaped

    def validate_response(
        self,
        raw: dict[str, Any],
        profile: ModelProfile,
        expected_count: int,
        correlation_id: UUID | None = None,
    ) -> tuple[list[list[float]], EmbeddingSpaceMeta]:
        """校验 Embedding 响应并按 index 恢复原始输入顺序。

        参数:
            raw: 提供商响应 JSON（已确认是对象）。
            profile: 当前画像（向量空间元数据）。
            expected_count: 期望向量条数（与输入条数一致）。
            correlation_id: 关联 ID。

        返回:
            tuple[list[list[float]], EmbeddingSpaceMeta]: 原顺序向量 + 空间 meta。

        异常:
            GatewayError: EMBED_SPACE_MISMATCH——meta 不完整/条数不符/维度
                不符/非有限或非数值；MODEL_SCHEMA_INVALID——data 缺失或为空、
                index 缺失（批量）/重复/越界/非整数、embedding 非列表。
        """
        meta = profile.embedding_space_meta()
        if meta is None:
            raise GatewayError(
                ErrorCode.EMBED_SPACE_MISMATCH,
                "Embedding 画像缺少已验证向量空间元数据",
                correlation_id,
                details=[
                    ErrorDetail(type="embedding_meta_incomplete", message="space/dimensions/metric")
                ],
                retryable=False,
            )
        data = raw.get("data")
        if not isinstance(data, list) or not data:
            raise GatewayError(
                ErrorCode.MODEL_SCHEMA_INVALID,
                "Embedding 响应 data 缺失或为空",
                correlation_id,
                details=[ErrorDetail(type="empty_response", message="data")],
                retryable=False,
            )
        if len(data) != expected_count:
            raise GatewayError(
                ErrorCode.EMBED_SPACE_MISMATCH,
                "向量条数与输入不一致",
                correlation_id,
                details=[
                    ErrorDetail(
                        type="vector_count",
                        message=f"expected={expected_count} actual={len(data)}",
                    )
                ],
                retryable=False,
            )
        positions: list[int | None] = []
        for item in data:
            if not isinstance(item, dict):
                raise GatewayError(
                    ErrorCode.MODEL_SCHEMA_INVALID,
                    "Embedding data 元素必须为对象",
                    correlation_id,
                    details=[ErrorDetail(type="embedding_item", message="not_object")],
                    retryable=False,
                )
            index = item.get("index")
            if index is None:
                positions.append(None)
            elif isinstance(index, bool) or not isinstance(index, int):
                raise GatewayError(
                    ErrorCode.MODEL_SCHEMA_INVALID,
                    "Embedding 响应 index 必须为整数",
                    correlation_id,
                    details=[ErrorDetail(type="embedding_index", message="type")],
                    retryable=False,
                )
            else:
                positions.append(index)
        if all(position is None for position in positions):
            # 单条请求兼容 WP-016 已验收画像/无 index 响应（位置 0 即原顺序）。
            if expected_count != 1:
                raise GatewayError(
                    ErrorCode.MODEL_SCHEMA_INVALID,
                    "Embedding 批量响应缺少 index，无法恢复原始顺序",
                    correlation_id,
                    details=[
                        ErrorDetail(type="embedding_index", message="missing_batch_index")
                    ],
                    retryable=False,
                )
            positions = [0]
        elif any(position is None for position in positions):
            raise GatewayError(
                ErrorCode.MODEL_SCHEMA_INVALID,
                "Embedding 响应 index 缺失不完整",
                correlation_id,
                details=[ErrorDetail(type="embedding_index", message="partial")],
                retryable=False,
            )
        resolved_positions: list[int] = []
        for position in positions:
            if position is None:
                raise GatewayError(
                    ErrorCode.MODEL_SCHEMA_INVALID,
                    "Embedding 响应 index 缺失不完整",
                    correlation_id,
                    details=[ErrorDetail(type="embedding_index", message="partial")],
                    retryable=False,
                )
            resolved_positions.append(position)
        if any(
            position < 0 or position >= expected_count
            for position in resolved_positions
        ):
            raise GatewayError(
                ErrorCode.MODEL_SCHEMA_INVALID,
                "Embedding 响应 index 越界",
                correlation_id,
                details=[ErrorDetail(type="embedding_index", message="out_of_range")],
                retryable=False,
            )
        if len(set(resolved_positions)) != expected_count:
            raise GatewayError(
                ErrorCode.MODEL_SCHEMA_INVALID,
                "Embedding 响应 index 重复或缺失",
                correlation_id,
                details=[ErrorDetail(type="embedding_index", message="duplicate")],
                retryable=False,
            )
        vectors: list[list[float] | None] = [None] * expected_count
        for item, position in zip(data, resolved_positions, strict=True):
            embedding = item.get("embedding")
            if not isinstance(embedding, list):
                raise GatewayError(
                    ErrorCode.MODEL_SCHEMA_INVALID,
                    "Embedding 响应缺少 embedding 列表",
                    correlation_id,
                    details=[ErrorDetail(type="embedding_value", message="not_list")],
                    retryable=False,
                )
            if len(embedding) != meta.dimensions:
                raise GatewayError(
                    ErrorCode.EMBED_SPACE_MISMATCH,
                    "向量维度与画像不一致",
                    correlation_id,
                    details=[
                        ErrorDetail(
                            type="embedding_dimensions",
                            message=f"expected={meta.dimensions} actual={len(embedding)}",
                        )
                    ],
                    retryable=False,
                )
            if not all(_is_number(value) for value in embedding):
                raise GatewayError(
                    ErrorCode.EMBED_SPACE_MISMATCH,
                    "向量含非数值或非有限值",
                    correlation_id,
                    details=[
                        ErrorDetail(type="embedding_value", message="not_finite_number")
                    ],
                    retryable=False,
                )
            vectors[position] = [float(value) for value in embedding]
        ordered: list[list[float]] = []
        for vector in vectors:
            if vector is None:
                raise GatewayError(
                    ErrorCode.MODEL_SCHEMA_INVALID,
                    "Embedding 响应缺少向量项",
                    correlation_id,
                    details=[ErrorDetail(type="embedding_index", message="missing")],
                    retryable=False,
                )
            ordered.append(vector)
        return ordered, meta


class RerankerApiAdapter:
    """Reranker 外部 API 适配器（OpenAI 兼容 /rerank，WP-017）。

    职责：query + documents + top_n 参数校验与载荷整形；响应
    results[].index/score 唯一性、范围、数量与有限值校验。
    """

    kind = ModelKind.RERANKER
    protocol = ProviderProtocol.OPENAI_COMPATIBLE
    endpoint_path = "/rerank"

    def validate_request(
        self,
        payload: dict[str, Any],
        profile: ModelProfile,
        correlation_id: UUID | None = None,
    ) -> tuple[int, int | None]:
        """校验 Reranker 请求并返回 (文档数, top_n)。

        参数:
            payload: 请求载荷（query/documents/top_n）。
            profile: 当前画像（接口签名统一保留；窗口上界由网关按
                effective_max_input 校验）。
            correlation_id: 关联 ID。

        返回:
            tuple[int, int | None]: 文档数量与 top_n（未指定为 None）。

        异常:
            GatewayError: PROVIDER_UNAVAILABLE——query/documents/top_n 形态非法。
        """
        query = payload.get("query")
        if not isinstance(query, str) or not query.strip():
            raise _invalid_request(
                "Reranker 请求缺少合法 query（非空字符串）",
                "query",
                "missing_or_empty",
                correlation_id,
            )
        documents = payload.get("documents")
        if not isinstance(documents, list) or not documents:
            raise _invalid_request(
                "Reranker 请求缺少合法 documents（非空字符串列表）",
                "documents",
                "missing_or_empty",
                correlation_id,
            )
        for document in documents:
            if not isinstance(document, str):
                raise _invalid_request(
                    "Reranker documents 元素必须为字符串",
                    "documents",
                    "item_type",
                    correlation_id,
                )
        # 冻结规格仅对 Embedding 规定「批量上限」（batch_limit/max_batch_size）；
        # Reranker 的文档规模由 M16 检索层的候选上限与画像窗口上界约束，
        # 这里不额外套用 Embedding 批量上限（避免 40→10 检索场景被默认 16 误拒）。
        top_n = payload.get("top_n")
        if top_n is not None and (
            isinstance(top_n, bool)
            or not isinstance(top_n, int)
            or top_n <= 0
            or top_n > len(documents)
        ):
            raise _invalid_request(
                "Reranker top_n 必须为 [1, documents 长度] 的整数",
                "top_n",
                "range",
                correlation_id,
            )
        return len(documents), top_n

    def build_payload(
        self, payload: dict[str, Any], profile: ModelProfile
    ) -> dict[str, Any]:
        """构造 Reranker 外部请求载荷（白名单参数 + 画像强制 model）。

        参数:
            payload: 已校验的模型请求载荷。
            profile: 当前画像。

        返回:
            dict: 发往 /rerank 的 JSON 载荷（不含端点/密钥）。
        """
        shaped = {
            key: value for key, value in payload.items() if key in _RERANK_ALLOWED_PARAMS
        }
        shaped["model"] = profile.external_model_id or profile.model
        return shaped

    def expected_result_count(
        self, document_count: int, top_n: int | None
    ) -> int:
        """计算合法重排结果条数：指定 top_n 时为 min(top_n, 文档数)。

        参数:
            document_count: 文档条数（>0）。
            top_n: 请求的 top_n（可为 None）。

        返回:
            int: 期望 results 条数。
        """
        if top_n is None:
            return document_count
        return min(top_n, document_count)

    def validate_response(
        self,
        raw: dict[str, Any],
        document_count: int,
        top_n: int | None,
        correlation_id: UUID | None = None,
    ) -> tuple[list[int], list[float]]:
        """校验 Reranker 响应 results 的 index/score/数量并返回规范化结果。

        参数:
            raw: 提供商响应 JSON（已确认是对象）。
            document_count: 请求文档数。
            top_n: 请求 top_n（可为 None）。
            correlation_id: 关联 ID。

        返回:
            tuple[list[int], list[float]]: 返回顺序的索引与分数（一一对应）。

        异常:
            GatewayError: MODEL_SCHEMA_INVALID——空结果/数量不符/项非对象/
                index 非整数/越界/重复/score 非有限数值。
        """
        results = raw.get("results")
        if not isinstance(results, list) or not results:
            raise GatewayError(
                ErrorCode.MODEL_SCHEMA_INVALID,
                "重排结果缺失或为空",
                correlation_id,
                details=[ErrorDetail(type="empty_results", message="results")],
                retryable=False,
            )
        expected = self.expected_result_count(document_count, top_n)
        if len(results) != expected:
            raise GatewayError(
                ErrorCode.MODEL_SCHEMA_INVALID,
                "重排结果数量与请求不符",
                correlation_id,
                details=[
                    ErrorDetail(
                        type="rerank_count",
                        message=f"expected={expected} actual={len(results)}",
                    )
                ],
                retryable=False,
            )
        indices: list[int] = []
        scores: list[float] = []
        for result in results:
            if not isinstance(result, dict):
                raise GatewayError(
                    ErrorCode.MODEL_SCHEMA_INVALID,
                    "重排结果项必须为对象",
                    correlation_id,
                    details=[ErrorDetail(type="rerank_item", message="not_object")],
                    retryable=False,
                )
            index = result.get("index")
            if (
                isinstance(index, bool)
                or not isinstance(index, int)
                or index < 0
                or index >= document_count
            ):
                raise GatewayError(
                    ErrorCode.MODEL_SCHEMA_INVALID,
                    "重排索引非法或越界",
                    correlation_id,
                    details=[ErrorDetail(type="rerank_index", message="range_or_type")],
                    retryable=False,
                )
            raw_score = (
                result.get("score")
                if "score" in result
                else result.get("relevance_score")
            )
            if not _is_number(raw_score):
                raise GatewayError(
                    ErrorCode.MODEL_SCHEMA_INVALID,
                    "重排分数非法（必须为有限数值）",
                    correlation_id,
                    details=[ErrorDetail(type="rerank_score", message="not_finite_number")],
                    retryable=False,
                )
            indices.append(index)
            scores.append(float(cast(float, raw_score)))
        if len(set(indices)) != len(indices):
            raise GatewayError(
                ErrorCode.MODEL_SCHEMA_INVALID,
                "重排索引重复",
                correlation_id,
                details=[ErrorDetail(type="rerank_index", message="duplicate")],
                retryable=False,
            )
        return indices, scores


def build_capability_payload(
    profile: ModelProfile, payload: dict[str, Any]
) -> dict[str, Any]:
    """按能力整形外部 API 请求载荷（Embedding/Reranker 适配器分派）。

    参数:
        profile: 当前画像。
        payload: 模型请求载荷（chat 族保持原样，仅注入 model）。

    返回:
        dict: 外部 API 请求载荷（不含端点/密钥）。

    异常:
        GatewayError: 能力适配器校验参数失败时上抛（白名单参数已校验）。
    """
    if profile.kind == ModelKind.EMBEDDING:
        return EmbeddingApiAdapter().build_payload(payload, profile)
    if profile.kind == ModelKind.RERANKER:
        return RerankerApiAdapter().build_payload(payload, profile)
    shaped = dict(payload)
    shaped["model"] = profile.external_model_id or profile.model
    return shaped
