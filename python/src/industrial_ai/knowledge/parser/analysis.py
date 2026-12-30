"""授权原件分析、候选登记与人工决策。

只消费已发布的解析记录、当次召回的证据和已提交的运行结果。输入不能
直接构造证据坐标、写事实状态或向知识库发布内容。
"""

from collections.abc import Callable, Mapping
from copy import deepcopy
from dataclasses import dataclass
from typing import Any, Protocol
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from industrial_ai.contracts.document import Digest, DocumentIR
from industrial_ai.contracts.errors import DomainError, ErrorCode


class Source(BaseModel):
    """上游发布记录及已提交分析输出的绑定。

    不能由 HTTP 客户端传入身份，需由受信读取端核定作用域及当前 ACL。
    """

    model_config = ConfigDict(extra="forbid", frozen=True, revalidate_instances="always")
    document_id: UUID
    version_id: UUID
    parse_id: UUID
    source_digest: Digest
    run_id: UUID
    output_digest: Digest
    dictionary_id: UUID
    dictionary_revision: int = Field(strict=True, ge=1)
    evidence_ids: tuple[UUID, ...] = Field(max_length=512)

    def require_evidence(self) -> None:
        """仅允许有已登记证据的运行继续提取和处理候选。

        已发布的解析结果即使没有可用证据，也可用于受权的资料概览。
        """
        if not self.evidence_ids:
            raise DomainError(ErrorCode.CITATION_INVALID, "资料分析未登记可用证据")


class Overview(BaseModel):
    """高层资料分析结果，保留原始定位与缺口。

    标题和表格位置可回查原文，表格差异不推断事实。
    """

    model_config = ConfigDict(extra="forbid", frozen=True)
    source: Source
    sample: tuple[int, ...]
    headings: tuple[tuple[int, str], ...] = Field(repr=False)
    tables: tuple[tuple[int, str, int], ...]
    warnings: tuple[str, ...]


class Evidence(Protocol):
    """当前 M22 证据需要的只读属性。

    具体类型仍使用事实引擎的 Evidence。
    """

    @property
    def evidence_id(self) -> UUID:
        """本轮原始登记号。

        不能由提取器分配。
        """
        ...

    @property
    def document_id(self) -> UUID:
        """固定原文档。

        不能在模型输出中改变。
        """
        ...

    @property
    def version_id(self) -> UUID:
        """固定来源版本。

        历史版本不可隐式替换。
        """
        ...


@dataclass(frozen=True, slots=True)
class Selection[C, E: Evidence]:
    """读取 M09 固定运行结果的单个建议和 M16 证据清单。

    claim 由 M22 的 Claim 校验，引用仅是本次实际入选的证据编号。
    """

    claim: C
    references: tuple[UUID, ...]
    registered: dict[UUID, E]


@dataclass(frozen=True, slots=True)
class Analysis[C: BaseModel, E: Evidence, P, D, R]:
    """按请求绑定 M11、M12、M16、M22 及 M09 端口。

    published 必须核对原件发布状态、项目、用途、运行权和本轮输出。
    selected 绑定不可变输出序号及其登记证据，不允许直接读取调用参数中的建议。
    """

    tenant: UUID
    project: UUID
    published: Callable[[UUID], tuple[Source, DocumentIR]]
    selected: Callable[[Source, int], Selection[C, E]]
    extract: Callable[[C, tuple[UUID, ...], dict[UUID, E]], P]
    propose: Callable[[P, str], R]
    linked: Callable[[Source, UUID, D], bool]
    decide: Callable[[UUID, D, str], R]

    def _source(self, run_id: UUID) -> tuple[Source, DocumentIR]:
        """只允许使用同一发布原件及本次已授权的解析记录。

        不用最新解析版本替代固定来源。
        """
        source, ir = self.published(run_id)
        source = Source.model_validate(source)
        if (
            source.run_id != run_id
            or ir.tenant_id != self.tenant
            or ir.project_id != self.project
            or ir.document_id != source.document_id
            or ir.version_id != source.version_id
            or ir.source_digest != source.source_digest
            or ir.parse_id != source.parse_id
            or len(set(source.evidence_ids)) != len(source.evidence_ids)
        ):
            raise DomainError(ErrorCode.ACL_DENIED, "资料或运行不可见")
        return source, ir

    def _require_current(self, original: Source, document: DocumentIR) -> None:
        """重读本次运行的原件、字典、输出摘要和已授权证据。

        端口调用可能耗时，旧授权无法证明现在可写。M22 写事务仍需锁定依据。
        """
        # 解析编号和原始字节摘要没有绑定资料空间、分级或原件引用。
        # 比对完整的冻结解析记录，防止发布端错用同号异域或已重分级的对象。
        latest, current = self._source(original.run_id)
        if latest != original or current != document:
            raise DomainError(ErrorCode.VERSION_CONFLICT, "分析来源或运行依据已变更")

    def overview(self, run_id: UUID) -> Overview:
        """返回可追溯样本位置、表格和解析警告。

        只提取标题与定位，不将表格公式或缺失值作为事实。
        """
        source, ir = self._source(run_id)
        return Overview(
            source=source,
            sample=ir.sample(),
            headings=tuple((b.order, b.text[:256]) for b in ir.blocks if b.kind == "heading")[:64],
            tables=tuple(
                (b.order, b.locator, len(b.cells)) for b in ir.blocks if b.kind == "table"
            ),
            warnings=tuple(x.code for x in ir.warnings),
        )

    def candidate(self, run_id: UUID, index: int, key: str) -> R:
        """每条提取单独提交可恢复的候选命令。

        执行端必须使同一次提取重试继续使用原幂等键。已提交的部分不因
        后续其他字段失败而再次生成，也不能将不相关证据混入该版本。
        """
        source, document = self._source(run_id)
        if type(index) is not int or not 0 <= index < 512:
            raise DomainError(ErrorCode.PLAN_LIMIT, "提取序号越界")
        source.require_evidence()
        result = self.selected(source, index)
        fields = result.claim.model_dump()
        if (
            fields.get("dictionary_id") != source.dictionary_id
            or fields.get("dictionary_revision") != source.dictionary_revision
        ):
            raise DomainError(ErrorCode.VERSION_CONFLICT, "事实字典版本不符")
        allowed = set(source.evidence_ids)
        refs = tuple(result.references)
        if not 1 <= len(refs) <= 16 or len(set(refs)) != len(refs):
            raise DomainError(ErrorCode.CITATION_INVALID, "候选缺失或重复证据")
        for ref in refs:
            item = result.registered.get(ref)
            if (
                ref not in allowed
                or item is None
                or item.evidence_id != ref
                or item.document_id != source.document_id
                or item.version_id != source.version_id
            ):
                raise DomainError(ErrorCode.CITATION_INVALID, "候选来源越界")
        # 仅保留本次选中的证据快照。提取端和登记端可能共用对象，
        # 保存对象引用无法识别提取期间发生的原地改绑。
        selected = {ref: result.registered[ref] for ref in refs}
        snapshot = deepcopy(selected)
        proposal = self.extract(result.claim, refs, selected)
        self._require_current(source, document)
        latest = self.selected(source, index)
        if (
            latest.claim.model_dump() != fields
            or latest.references != refs
            or any(latest.registered.get(ref) != snapshot[ref] for ref in refs)
        ):
            raise DomainError(ErrorCode.VERSION_CONFLICT, "提取建议或登记证据已变化")
        return self.propose(proposal, key)

    def review(self, run_id: UUID, candidate_id: UUID, decision: D, key: str) -> R:
        """仅转交同一运行下的真实人工决策。

        冲突集合、CAS、权限和签核仍由事实服务于提交事务内最终复核。
        """
        source, document = self._source(run_id)
        source.require_evidence()
        if self.linked(source, candidate_id, decision) is not True:
            raise DomainError(ErrorCode.ACL_DENIED, "候选不属于本次资料分析")
        self._require_current(source, document)
        # 复核原件时候选可能已撤回，拒绝沿用上一次的决策权限。
        if self.linked(source, candidate_id, decision) is not True:
            raise DomainError(ErrorCode.ACL_DENIED, "候选关联已失效")
        return self.decide(candidate_id, decision, key)


type Handler = Callable[[Mapping[str, Any]], Mapping[str, Any]]


def analysis_nodes[T](
    factory: Callable[[str, str, str, str, Handler], T],
    reviewed: Callable[[str, str], bool],
    retrieve: Handler,
    parse: Handler,
    extract: Handler,
) -> tuple[T, ...]:
    """为 M07 提供 N06、N07、N08 的受审部署绑定。

    提取处理器只能调用候选端口。每个处理器自行从受信的 M09 运行上下文
    获取固定配置、预算、访问范围与命令键。
    """

    def guard(name: str, handler: Handler) -> Handler:
        """封装已审核的固定处理器。

        不使用工作流输入寻找代码。
        """

        def invoke(payload: Mapping[str, Any]) -> Mapping[str, Any]:
            """调用前检查实时撤权。

            拒绝时不向下游传递请求。
            """
            if reviewed(name, "1") is not True:
                raise DomainError(ErrorCode.NODE_DISABLED, "资料节点不可用")
            return handler(payload)

        return invoke

    entries = (
        ("retrieval", "M16.retrieval", retrieve),
        ("parser", "M12.parser", parse),
        ("fact_extract", "M22.fact_extract", extract),
    )
    return tuple(
        factory(key, "1", name, "1", guard(name, handler))
        for key, name, handler in entries
        if callable(handler) and reviewed(name, "1") is True
    )
