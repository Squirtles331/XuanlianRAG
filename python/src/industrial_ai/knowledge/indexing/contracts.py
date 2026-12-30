"""向量空间、索引代际、投递和核验的版本合同。

空间身份独立于文档。点身份同时绑定代际和子片，不能因正文相同而共用点。
受信工作单元传递原文字段，投影载荷和对账结果不包含原文。
"""

from hashlib import sha256
from typing import Annotated, Literal, Self
from uuid import UUID, uuid5

from pydantic import BaseModel, ConfigDict, Field, model_validator

type Classification = Literal["D1_public", "D2_internal", "D3_restricted"]
type Digest = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
type Label = Annotated[str, Field(min_length=1, max_length=256, pattern=r"^\S+$")]
type Count = Annotated[int, Field(ge=0, strict=True)]
type Vector = tuple[float, ...]
type Stage = Literal["BUILDING", "VERIFIED", "INVALID"]
type Purpose = Literal["build", "reuse", "project", "verify", "read"]


class _Contract(BaseModel):
    """不可变索引合同。

    不允许非有限数，防止错误消息泄露输入或向量。
    """

    model_config = ConfigDict(
        extra="forbid", frozen=True, allow_inf_nan=False, hide_input_in_errors=True
    )


class EmbeddingSpace(_Contract):
    """确定向量兼容域的全部配置。

    模型观测修订、预处理、输入模式、距离或安全域任一变化都必须另建空间。
    只处理子片原字面，不进行本地模型推理。
    """

    profile_id: UUID
    profile_revision: int = Field(gt=0, strict=True)
    provider: Label
    model: Label
    model_revision: Label
    name: Label
    dimensions: int = Field(gt=0, le=65536, strict=True)
    metric: Literal["cosine", "dot", "euclid", "manhattan"]
    security_domain: UUID
    preprocess: Literal["verbatim.v1"] = "verbatim.v1"
    input_schema: Literal["child.text.v1"] = "child.text.v1"

    @property
    def space_id(self) -> UUID:
        """按完整配置生成稳定的空间引用。

        安全域由服务端发布配置指定，不能由上传者选择或覆盖。
        """
        return uuid5(self.security_domain, sha256(self.model_dump_json().encode()).hexdigest())


class DocumentScope(_Contract):
    """一次处理所需的完整目录范围。

    知识库空间与向量空间含义不同，禁止替代或混用。
    """

    tenant_id: UUID
    project_id: UUID
    knowledge_space_id: UUID
    document_id: UUID
    version_id: UUID
    classification: Classification


class IndexOrigin(DocumentScope):
    """确定单一授权原版中的切片集合。

    重切或更换分段策略时不得复用另一集合的投递记录。
    """

    chunk_set_id: UUID


class SourceChunk(_Contract):
    """受权读取的单个子片。

    父片只保存回填引用，不重复向模型发送父片正文。
    """

    chunk_id: UUID
    parent_id: UUID
    ordinal: int = Field(ge=1, strict=True)
    content_hash: Digest
    text: str = Field(min_length=1, max_length=8192, repr=False)

    @model_validator(mode="after")
    def exact(self) -> Self:
        """确保向量输入与已登记的字面一致。

        不替换数字、空白、换行或单位。
        """
        if not self.text.strip() or sha256(self.text.encode()).hexdigest() != self.content_hash:
            raise ValueError("子片摘要不匹配")
        return self


class IndexSource(IndexOrigin):
    """受权版本和顺序完整的子片快照。

    序号和数量既用于幂等批次，也用于核验首中尾样本。
    """

    chunks: tuple[SourceChunk, ...] = Field(min_length=1, max_length=20000, repr=False)

    @model_validator(mode="after")
    def complete(self) -> Self:
        """拒绝缺号、乱序或重复子片。

        不能把被截断的预览页当成完整原版。
        """
        if len({c.chunk_id for c in self.chunks}) != len(self.chunks) or any(
            c.ordinal != n for n, c in enumerate(self.chunks, 1)
        ):
            raise ValueError("子片集合不完整")
        return self

    def origin(self) -> IndexOrigin:
        """仅向审批、审计和主库传递范围字段。

        不把正文或向量序列化进身份记录。
        """
        return IndexOrigin(**{k: getattr(self, k) for k in IndexOrigin.model_fields})


class EmbeddingBatch(IndexOrigin):
    """交给受控模型网关的一批原文。

    稳定批次号引用一次业务动作，租约重试不得重新分配调用身份。
    """

    generation_id: UUID
    actor_id: UUID
    trace_id: UUID
    batch_id: UUID
    chunk_ids: tuple[UUID, ...] = Field(min_length=1, max_length=512)
    texts: tuple[str, ...] = Field(min_length=1, max_length=512, repr=False)

    @model_validator(mode="after")
    def paired(self) -> Self:
        """要求位置和输入逐项对应。

        单次外发不允许空文本或同一子片重复入批。
        """
        if (
            len(self.texts) != len(self.chunk_ids)
            or len(set(self.chunk_ids)) != len(self.texts)
            or any(not t.strip() for t in self.texts)
        ):
            raise ValueError("模型批次不完整")
        return self


class PointPayload(IndexOrigin):
    """向量服务的最小定位信息。

    不向派生库传递标题、正文、文件名、审批证明或可用作授权的凭据。
    """

    space_id: UUID
    security_domain: UUID
    generation_id: UUID
    chunk_id: UUID
    parent_id: UUID
    ordinal: int = Field(gt=0, strict=True)
    content_hash: Digest
    input_hash: Digest

    @property
    def point_id(self) -> UUID:
        """同代际同子片的写入复用相同点号。

        不同代际的迟到写入无法覆盖新点。
        """
        return uuid5(self.generation_id, str(self.chunk_id))


class VectorPoint(_Contract):
    """一次明确携带向量的投影操作。

    仅允许指定编号的稠密向量，不接收文本或自动推理请求。
    """

    point_id: UUID
    payload: PointPayload
    vector: Vector = Field(min_length=1, max_length=65536, repr=False)

    @model_validator(mode="after")
    def bound(self) -> Self:
        """禁止投递的点号与其声明的业务位置分离。

        实际维数和向量内容另由写入和对账双方核对。
        """
        if self.point_id != self.payload.point_id:
            raise ValueError("向量点编号不匹配")
        return self


class PointPage(_Contract):
    """向量目标按自身稳定游标返回的一页。

    下一页的起点由目标决定，不能用主库最后一个编号代替。
    """

    points: tuple[VectorPoint, ...] = Field(max_length=512, repr=False)
    next_cursor: UUID | None


class ProjectionDelivery(_Contract):
    """PG 登记的批次意图及不可变向量回执。

    已发送但无明确结果时保留 REQUESTED，恢复前禁止再次计费。
    """

    batch_id: UUID
    payload: PointPayload
    state: Literal["REQUESTED", "EMBEDDED", "DELIVERED"]
    vector_hash: Digest | None
    reused_from: UUID | None


class IndexGeneration(IndexOrigin):
    """带来源及核验状态的不可变代际视图。

    VERIFIED 只表示投影核验成功，是否允许使用由当前目录、绑定与审批决定。
    """

    generation_id: UUID
    space_id: UUID
    request_id: UUID
    actor_id: UUID
    trace_id: UUID
    build_order: int = Field(gt=0)
    revision: int = Field(gt=0)
    state: Stage
    expected_count: int = Field(ge=1, le=20000)
    actual_count: Count | None
    verification_ref: UUID | None

    @model_validator(mode="after")
    def ready(self) -> Self:
        """缺失核验引用或数量不符时禁止报告代际可用。

        尚未扫描的实际数量使用未知值。
        """
        if self.generation_id != uuid5(self.chunk_set_id, f"{self.space_id}/{self.request_id}"):
            raise ValueError("代际编号不匹配")
        if self.state == "BUILDING":
            if (
                self.revision != 1
                or self.verification_ref is not None
                or self.actual_count is not None
            ):
                raise ValueError("构建中的代际不能持有核验结果")
            return self
        # 旧报告即使同属一个代际，也不能替代本次修订的核验回执。
        if (
            self.revision < 2
            or self.verification_ref != uuid5(self.generation_id, f"report/{self.revision}")
            or self.actual_count is None
        ):
            raise ValueError("代际核验引用与修订不匹配")
        if self.state == "VERIFIED" and self.actual_count != self.expected_count:
            raise ValueError("未完成核验的代际")
        return self


class Reconciliation(_Contract):
    """一次完整扫描的分母、方向性差异和可见性抽查。

    同编号但载荷、向量或词法不一致不会被计作成功。
    """

    generation_id: UUID
    expected_count: Count
    actual_count: Count
    matched_count: Count
    missing_count: Count
    orphan_count: Count
    mismatch_count: Count
    duplicate_count: Count
    source_pages: Count
    target_pages: Count
    samples_checked: Count
    sample_failures: Count
    elapsed_ms: Count

    @property
    def passed(self) -> bool:
        """对账只有在完整、可检索并且所有数量一致时才通过。

        空集合和未执行的抽查均不可视为成功。
        """
        return (
            self.expected_count > 0
            and self.source_pages > 0
            and self.target_pages > 0
            and self.expected_count == self.actual_count == self.matched_count
            and self.samples_checked
            == len({1, (self.expected_count + 1) // 2, self.expected_count})
            and not any(
                (
                    self.missing_count,
                    self.orphan_count,
                    self.mismatch_count,
                    self.duplicate_count,
                    self.sample_failures,
                )
            )
        )


class LexicalHit(_Contract):
    """经当前代际与目录复核的词法候选。

    只携带定位和词法分值，不返回原文或授权信息。
    """

    generation_id: UUID
    chunk_set_id: UUID
    chunk_id: UUID
    parent_id: UUID
    score: float
