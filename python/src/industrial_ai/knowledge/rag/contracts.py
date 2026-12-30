"""混合检索的不可变画像、查询计划、授权快照和排名合同。

原问及改写只在当前受权调用中使用，不进入审计或错误明细。候选只携带固定
来源和实际分值，不能以命中的事实代替文档审批或正文授权。
"""

from collections.abc import Mapping
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from industrial_ai.contracts.document import BBox, Index, Locator
from industrial_ai.contracts.errors import ErrorCode

type Route = Literal["dense", "fts", "exact"]
type Size = Annotated[int, Field(strict=True, ge=1, le=40)]
type Revision = Annotated[int, Field(strict=True, ge=1)]
type Digest = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
type Term = Annotated[str, Field(strict=True, min_length=1, max_length=256)]
type Text = Annotated[str, Field(strict=True, min_length=1, max_length=2048)]
type Duration = Annotated[int, Field(strict=True, ge=0)]


class _Contract(BaseModel):
    """只接收本协议声明的字段，跨端口重新核验已构造实例。

    禁止非有限打分、运行时注入配置及异常字符串暴露原始输入。
    """

    model_config = ConfigDict(
        extra="forbid",
        frozen=True,
        allow_inf_nan=False,
        hide_input_in_errors=True,
        revalidate_instances="always",
    )


class RerankPolicy(_Contract):
    """固定同一智能体发布下的重排画像、候选数和降级边界。

    默认关键业务需要真实重排。只有显式指定可选重排和评测审批引用的版本
    才可使用既有融合顺序，审批是否仍生效由交付事务复查。
    """

    profile_id: UUID
    profile_revision: Revision
    candidate_limit: Size = 40
    top_n: int = Field(default=10, strict=True, ge=1, le=10)
    required: bool = Field(default=True, strict=True)
    rrf_fallback_ref: UUID | None = None
    fill_parents: bool = Field(default=True, strict=True)

    @model_validator(mode="after")
    def fixed(self) -> Self:
        """拒绝无效模型引用、矛盾的降级配置及空审批标识。

        候选不足时实际返回数量按可用输入收窄。
        """
        if not self.profile_id.int or self.required != (self.rrf_fallback_ref is None):
            raise ValueError("重排画像与降级约束不符")
        if self.rrf_fallback_ref is not None and not self.rrf_fallback_ref.int:
            raise ValueError("重排降级审批引用无效")
        return self


class EvidenceBudget(_Contract):
    """由工作进程预留的证据正文额度和必须出现的原样字面。

    按 UTF-8 字节保守计量。字面覆盖只辅助选片，不能据此确认事实或替代引用核验。
    """

    token_limit: int = Field(strict=True, ge=1)
    required_terms: tuple[Term, ...] = Field(default=(), max_length=32, repr=False)

    @model_validator(mode="after")
    def distinct(self) -> Self:
        """必要条件逐项计数，不允许空白或重复字面虚增覆盖。

        配额仅用于当前任务，不能从问题正文或模型输出中领取。
        """
        if len(set(self.required_terms)) != len(self.required_terms) or any(
            not term.strip() for term in self.required_terms
        ):
            raise ValueError("证据覆盖条件无效")
        return self


class RetrievalProfile(_Contract):
    """由智能体发布清单固定的检索策略。

    画像只约束授权后的通道和数量。词法降级还要核验真实评测与批准，
    不能通过在问题中声明策略或提高上限来扩大范围。
    """

    space_id: UUID
    mode: Literal["hybrid", "lexical", "dense"] = "hybrid"
    dense_limit: Size = 40
    fts_limit: Size = 40
    exact_limit: Size = 40
    merge_limit: Size = 40
    max_rewrites: int = Field(default=3, strict=True, ge=0, le=3)
    dictionary: tuple[Term, ...] = Field(default=(), max_length=1024, repr=False)
    synonyms: tuple[tuple[Term, Term], ...] = Field(default=(), max_length=128, repr=False)
    lexical_fallback_ref: UUID | None = None
    rrf_k: Literal[60] = 60
    rerank: RerankPolicy | None = None

    @classmethod
    def from_manifest(cls, config: Mapping[str, object]) -> Self:
        """从已发布的顶层字段恢复不可变重排策略。

        发布服务要求修订号和数量等受保护字段在配置模式中逐一声明。
        仅在发布摘要、审批和权限已经核实后组装内部结构，不接受嵌套覆盖。
        """
        values = dict(config)
        if "rerank" in values:
            raise ValueError("重排发布字段必须逐项声明")
        fields = {
            key.removeprefix("rerank_"): values.pop(key)
            for key in tuple(values)
            if key.startswith("rerank_")
        }
        if fields:
            values["rerank"] = RerankPolicy.model_validate(fields)
        return cls.model_validate(values)

    def to_manifest(self) -> dict[str, object]:
        """生成发布配置的顶层字段，不包含内部嵌套对象。

        只输出显式配置，保留已发布清单省略默认值的约定。调用方仍须
        使用发布服务校验模式、固定摘要并取得审批。
        """
        config = self.model_dump(mode="json", exclude={"rerank"}, exclude_unset=True)
        if self.rerank is not None:
            config.update(
                {
                    f"rerank_{key}": value
                    for key, value in self.rerank.model_dump(
                        mode="json", exclude_unset=True
                    ).items()
                }
            )
        return config

    @model_validator(mode="after")
    def bounded(self) -> Self:
        """限制字面词典和同义映射规模，拒绝冲突、空白边界和控制字符。

        词项仅能用于确定性文本匹配，不接受可执行表达式或用户提供的正则。
        """
        if not self.space_id.int or (
            self.lexical_fallback_ref is not None
            and (self.mode != "hybrid" or not self.lexical_fallback_ref.int)
        ):
            raise ValueError("检索空间或降级依据无效")
        if len(set(self.dictionary)) != len(self.dictionary) or len(set(self.synonyms)) != len(
            self.synonyms
        ):
            raise ValueError("画像词项重复")
        if any(a == b for a, b in self.synonyms):
            raise ValueError("同义词不能映射到自身")
        for word in (*self.dictionary, *(v for pair in self.synonyms for v in pair)):
            if word != word.strip() or not word.isprintable():
                raise ValueError("词项不可用")
        return self

    def limit(self, route: Route) -> int:
        """按路返回已发布的候选上限。

        融合只看路内名次，不以原始分值跨度量加权。
        """
        return {"dense": self.dense_limit, "fts": self.fts_limit, "exact": self.exact_limit}[route]


class QueryPlan(_Contract):
    """保留原问题和经过保护规则的有限改写。

    第一项始终是原问。分类及关键词是检索提示，不是访问控制条件。
    """

    original: Text = Field(repr=False)
    classification: Literal["identifier", "clause", "parameter", "date", "general"]
    identifiers: tuple[Term, ...] = Field(max_length=128, repr=False)
    keywords: tuple[Term, ...] = Field(max_length=32, repr=False)
    protected: tuple[Term, ...] = Field(max_length=128, repr=False)
    rewrites: tuple[Text, ...] = Field(max_length=3, repr=False)
    warnings: tuple[str, ...] = ()

    @property
    def variants(self) -> tuple[str, ...]:
        """按稳定次序交付原问及改写。

        各分支的查询序号从零开始，与嵌入批次位置相同。
        """
        return (self.original, *self.rewrites)


class Binding(_Contract):
    """固定知识发布清单中一个原版的完整定位。

    切换代际必须更新固定绑定，失效时不从数据库自行选择其他原版。
    """

    knowledge_space_id: UUID
    document_id: UUID
    version_id: UUID
    chunk_set_id: UUID
    generation_id: UUID
    space_id: UUID


class ActiveBinding(Binding):
    """已在原版目录和投影主库当次复核的绑定。

    每个分支和交付前比较修订，可发现查询期间切换或重新核验的代际。
    """

    document_revision: Revision
    generation_revision: Revision
    approval_id: UUID


class Snapshot(_Contract):
    """仅由受信端口从已发布的智能体及当前授权目录解析。

    快照不能授予访问权。所有分支必须且只能在固定范围内搜索。
    """

    tenant_id: UUID
    project_id: UUID
    actor_id: UUID
    trace_id: UUID
    agent_id: UUID
    release_id: UUID
    profile_id: UUID
    profile_version: Term
    profile_digest: Digest
    profile: RetrievalProfile
    bindings: tuple[ActiveBinding, ...] = Field(min_length=1, max_length=128)
    metric: Literal["cosine", "dot", "euclid", "manhattan"]

    @model_validator(mode="after")
    def isolated(self) -> Self:
        """绑定保持唯一，同一版本及子片不能在不同代际重复计分。

        不接受同维度但模型或安全域不同的向量空间。
        """
        if any(b.space_id != self.profile.space_id for b in self.bindings):
            raise ValueError("绑定跨越向量空间")
        for field in ("version_id", "generation_id", "chunk_set_id"):
            if len({getattr(b, field) for b in self.bindings}) != len(self.bindings):
                raise ValueError("知识绑定重复")
        return self


class Variant(_Contract):
    """单路查询使用的字面输入。

    词法与精确匹配共享相同的查询序号，正文、词项不进入调用轨迹日志。
    """

    index: int = Field(strict=True, ge=0, le=3)
    text: Text = Field(repr=False)
    terms: tuple[Term, ...] = Field(max_length=32, repr=False)
    protected: tuple[Term, ...] = Field(max_length=128, repr=False)


class Source(_Contract):
    """一个可回查的已交付子片定位，尚未授予展示原文的权限。

    后续重排、父片或引用读取均须使用同一版本、集合及摘要另行复核。
    """

    generation_id: UUID
    chunk_set_id: UUID
    chunk_id: UUID
    parent_id: UUID
    ordinal: Revision
    content_hash: Digest


class Hit(_Contract):
    """一条原始召回记录，保留未归一化分值。

    距离和相似度的优劣方向由同一发布空间决定，跨路只比较名次。
    """

    source: Source
    score: float = Field(strict=True)


class Branch(_Contract):
    """一次实际执行的通道与查询位置，空结果也需记录。

    结果按原始分值及稳定子片编号排序，最多保留该路的上限。
    """

    route: Route
    variant: int = Field(strict=True, ge=0, le=3)
    elapsed_ms: Duration
    hits: tuple[Hit, ...] = Field(max_length=40, repr=False)


class Rank(_Contract):
    """同一子片在一条召回通道内的最佳出现和最终去重名次。

    variant_rank 是单次检索名次，rank 是路内合并后实际参与 RRF 的名次。
    """

    route: Route
    variant: int = Field(strict=True, ge=0, le=3)
    variant_rank: Size
    rank: Size
    raw_score: float = Field(strict=True)


class EvidenceCandidate(_Contract):
    """已复核但未重排、未触发原文回填的候选。

    所有来源和贡献名次均可与本次发布快照及分支轨迹交叉核对。
    """

    binding: ActiveBinding
    source: Source
    rank: Size
    score: float = Field(gt=0)
    contributions: tuple[Rank, ...] = Field(min_length=1, max_length=3)


class RankedHit(_Contract):
    """重排或降级后的一条命中，保留原始融合名次和子片来源。

    index 是本次输入的零基位置。rank 是返回顺序的一基名次，分值来源由排序记录明确。
    """

    candidate: EvidenceCandidate
    index: int = Field(strict=True, ge=0, lt=40)
    rank: int = Field(strict=True, ge=1, le=10)
    score: float = Field(strict=True)


class QuoteSpan(_Contract):
    """一段可回查的正文或表格定位，所有偏移采用左闭右开字符区间。

    start 和 end 属于返回片段，原版和清洗版位置分别保留。
    页码、单元格、表头和公式类型按实际来源透传，不为缺失定位造值。
    """

    order: Index
    locator: Locator = Field(repr=False)
    page: Index | None
    bbox: BBox | None
    line: Index | None
    end_line: Index | None
    sheet: str | None = Field(repr=False)
    table_id: Locator | None
    cell: Index | None
    row: Index | None
    column: Index | None
    row_span: Index | None
    col_span: Index | None
    header: bool
    header_ref: Locator | None
    field: Literal["text", "cached", "formula"]
    raw_start: int
    raw_end: int
    clean_start: int
    clean_end: int
    start: int
    end: int
    repeated: bool


class Citation(_Contract):
    """一份当前可读的证据来源，定位实际返回的父片或子片。

    多个子片命中同一父片时共用一个证据号并保留各自名次。另一个原版即使
    内容相同也有独立的证据号、分级与位置，不能凭相同摘要借用其授权。
    """

    evidence_id: UUID
    tenant_id: UUID
    project_id: UUID
    binding: ActiveBinding
    profile_id: UUID
    profile_version: Term
    source_ref: UUID
    parse_id: UUID
    clean_id: UUID
    classification: Literal["D1_public", "D2_internal", "D3_restricted"]
    kind: Literal["child", "parent"]
    chunk_id: UUID
    ordinal: Revision
    content_hash: Digest
    headings: tuple[str, ...] = Field(max_length=16, repr=False)
    spans: tuple[QuoteSpan, ...] = Field(min_length=1, max_length=4096, repr=False)
    warnings: tuple[str, ...]
    matches: tuple[RankedHit, ...] = Field(min_length=1, max_length=10)


class Passage(_Contract):
    """预算内去重后的证据正文，只供已授权的后续编排使用。

    相同字面的全部实际出处会一并保留，派生分级取最严格来源。
    """

    text: str = Field(min_length=1, max_length=8192, repr=False)
    content_hash: Digest
    token_count: Revision
    classification: Literal["D1_public", "D2_internal", "D3_restricted"]
    citations: tuple[Citation, ...] = Field(min_length=1, max_length=10, repr=False)


class Ranking(_Contract):
    """保留实际重排输入数量、返回次序、降级凭据和回填开销。

    重排分与融合分采用各自的原值，禁止把降级分当成供应商分数。
    """

    profile_id: UUID
    profile_revision: Revision
    input_count: Size
    source: Literal["reranker", "rrf"]
    items: tuple[RankedHit, ...] = Field(min_length=1, max_length=10)
    fallback_ref: UUID | None
    failure: ErrorCode | None
    rerank_ms: Duration
    backfill_ms: Duration
    token_limit: Revision
    token_count: int = Field(strict=True, ge=0)
    passages: tuple[Passage, ...] = Field(max_length=10, repr=False)
    warnings: tuple[str, ...]

    @model_validator(mode="after")
    def verified(self) -> Self:
        """按实际交付字节复算使用量并核对排序来源。

        防止标识冲突、缓存误计或重组时漏记正文导致超额。
        降级必须同时提供失败分类和批准引用，名次不得被重新编号。
        """
        if (
            self.token_count > self.token_limit
            or sum(len(p.text.encode()) for p in self.passages) != self.token_count
            or any(p.token_count != len(p.text.encode()) for p in self.passages)
        ):
            raise ValueError("交付证据与正文预算不符")
        if (self.source == "rrf") != (self.failure is not None) or (self.source == "rrf") != (
            self.fallback_ref is not None
        ):
            raise ValueError("降级与重排来源不一致")
        if (
            len({h.index for h in self.items}) != len(self.items)
            or any(
                h.rank != rank or h.index >= self.input_count or h.candidate.rank != h.index + 1
                for rank, h in enumerate(self.items, 1)
            )
            or (
                self.source == "rrf"
                and any(
                    h.rank != h.candidate.rank or h.score != h.candidate.score for h in self.items
                )
            )
        ):
            raise ValueError("重排名次与输入不一致")
        return self


class RagResult(_Contract):
    """检索阶段的输出，无命中时显式标记证据不足。

    没有重排配置时只交付候选。启用回填后仅 ranking.passages 中的证据可供
    引用。问题与证据均限本次授权工作上下文使用，禁止记录完整结果。
    """

    outcome: Literal["CANDIDATES", "EVIDENCE", "NO_EVIDENCE"]
    agent_id: UUID
    release_id: UUID
    profile_id: UUID
    profile_version: Term
    profile_digest: Digest
    trace_id: UUID
    plan: QueryPlan = Field(repr=False)
    branches: tuple[Branch, ...] = Field(max_length=12, repr=False)
    candidates: tuple[EvidenceCandidate, ...] = Field(max_length=40, repr=False)
    ranking: Ranking | None = Field(default=None, repr=False)
    warnings: tuple[str, ...]
    fallback_ref: UUID | None
    embedding_ms: Duration | None
    planning_ms: Duration
    fusion_ms: Duration
    elapsed_ms: Duration
