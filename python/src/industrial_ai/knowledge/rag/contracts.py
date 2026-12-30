"""混合检索的不可变画像、查询计划、授权快照和排名合同。

原问及改写只在当前受权调用中使用，不进入审计或错误明细。候选只携带固定
来源和实际分值，不能以命中的事实代替文档审批或正文授权。
"""

from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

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


class RagResult(_Contract):
    """检索阶段的输出，无命中时显式标记证据不足。

    不包含回答、文档正文和向量。原始查询仅向本次已授权的工作上下文返回。
    """

    outcome: Literal["CANDIDATES", "NO_EVIDENCE"]
    agent_id: UUID
    release_id: UUID
    profile_id: UUID
    profile_version: Term
    profile_digest: Digest
    trace_id: UUID
    plan: QueryPlan = Field(repr=False)
    branches: tuple[Branch, ...] = Field(max_length=12, repr=False)
    candidates: tuple[EvidenceCandidate, ...] = Field(max_length=40, repr=False)
    warnings: tuple[str, ...]
    fallback_ref: UUID | None
    embedding_ms: Duration | None
    planning_ms: Duration
    fusion_ms: Duration
    elapsed_ms: Duration
