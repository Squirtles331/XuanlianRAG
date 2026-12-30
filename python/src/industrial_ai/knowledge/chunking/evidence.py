"""按已授权的精确子片引用读取重排输入及原版证据。

调用方在同一事务核定主体、版本、代际及投递。这里仅回查不可变切片，
不从正文反搜位置，不扩展到相邻片段，也不把子片可读解释为父块可读。
"""

import json
import re
from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import asdict, dataclass
from typing import Literal
from uuid import UUID

from sqlalchemy import Connection, text

from industrial_ai.contracts.document import MAX_BLOCKS, MAX_CELLS, MAX_PAGES
from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.knowledge.chunking.contracts import (
    MAX_CHUNKS,
    MAX_SPANS,
    ChildChunk,
    ChunkOrigin,
    ParentChunk,
    digest,
)
from industrial_ai.knowledge.chunking.engine import account_record
from industrial_ai.knowledge.chunking.planning import count


@dataclass(frozen=True, slots=True, repr=False)
class EvidenceRef:
    """受信调用方已核对的子片出处和投递摘要。

    知识空间属于原版目录。切片编号只有连同集合和原版域才可用于寻址。
    """

    tenant_id: UUID
    project_id: UUID
    knowledge_space_id: UUID
    document_id: UUID
    version_id: UUID
    classification: Literal["D1_public", "D2_internal", "D3_restricted"]
    chunk_set_id: UUID
    chunk_id: UUID
    parent_id: UUID
    ordinal: int
    content_hash: str


@dataclass(frozen=True, slots=True, repr=False)
class EvidencePair:
    """回查到的原版、解析和清洗修订，以及本次可用的切片。

    每层各有独立的片内偏移、正文摘要及原件定位。未获父块权限时，
    子片仍使用自己的定位，不能据父编号自行补读上下文。
    """

    source_ref: UUID
    parse_id: UUID
    clean_id: UUID
    child: ChildChunk
    parent: ParentChunk | None


type _Key = tuple[UUID, UUID]
type _Refs = tuple[EvidenceRef, ...]
type _Authorize = Callable[[Connection, EvidenceRef], bool]


@dataclass(frozen=True, slots=True, repr=False)
class _Set:
    """已按真实清洗修订和存储策略复算身份的集合。

    仅使用登记的数量校验命中序号，不为读取单条证据而展开所有兄弟块。
    """

    origin: ChunkOrigin
    parents: int
    children: int


@dataclass(slots=True)
class _Budget:
    """一次回填中两层记录共用的累计上限。

    多份宽表可能同时命中，不能让每个集合各自耗尽整批定位预算。
    """

    size: int = 0
    spans: int = 0

    def add(self, block: ChildChunk | ParentChunk) -> None:
        """逐条计算实际记录大小和定位数量。

        同一个父块只在首次读取时计量，超限时不返回被截断的证据。
        """
        self.size = account_record(self.size, block)
        self.spans += len(block.spans)
        if self.spans > MAX_SPANS:
            raise DomainError(ErrorCode.DOC_LIMIT, "证据定位总量超限")


# 每条记录保留完整联合键。不能把各列拆成独立的 ANY 列表，否则不同版本
# 之间可能交叉匹配。这里的参数只有内部引用，不收正文、位置或查询表达式。
_REQUEST = """
    FROM jsonb_to_recordset(CAST(convert_from(:refs,'UTF8') AS jsonb))
      AS q(tenant_id uuid,project_id uuid,knowledge_space_id uuid,document_id uuid,
           version_id uuid,classification text,chunk_set_id uuid,chunk_id uuid,
           parent_id uuid,ordinal integer,content_hash text)
"""


def _params(refs: Iterable[EvidenceRef]) -> dict[str, bytes]:
    """将已限量的引用作为一个参数交付主库。

    集合、子片、父块分别批量定位，同一父块只需读取一次。
    """
    return {"refs": json.dumps([asdict(ref) for ref in refs], default=str).encode()}


def _origins(conn: Connection, refs: _Refs) -> dict[UUID, _Set]:
    """核对本次引用的版本域和切片集合身份。

    集合只保存清洗修订及其摘要。沿复合外键提取重算身份所需的来源元数据，
    不向应用返回整份清洗正文。历史策略按保存时的边界版本校验。
    """
    if not isinstance(refs, tuple) or len(refs) > 40:
        raise DomainError(ErrorCode.DOC_LIMIT, "证据引用超限")
    if not refs:
        return {}
    unique: dict[UUID, EvidenceRef] = {}
    versions: dict[UUID, UUID] = {}
    seen: set[_Key] = set()
    for ref in refs:
        if (
            type(ref) is not EvidenceRef
            or not all(
                isinstance(value, UUID) and value.int
                for value in (
                    ref.tenant_id,
                    ref.project_id,
                    ref.knowledge_space_id,
                    ref.document_id,
                    ref.version_id,
                    ref.chunk_set_id,
                    ref.chunk_id,
                    ref.parent_id,
                )
            )
            or ref.classification not in ("D1_public", "D2_internal", "D3_restricted")
            or type(ref.ordinal) is not int
            or not 1 <= ref.ordinal <= MAX_CHUNKS
            or not isinstance(ref.content_hash, str)
            or not re.fullmatch("[0-9a-f]{64}", ref.content_hash)
            or ref.chunk_id == ref.parent_id
        ):
            raise DomainError(ErrorCode.MODEL_SCHEMA_INVALID, "证据引用无效")
        first = unique.setdefault(ref.chunk_set_id, ref)
        key = ref.chunk_set_id, ref.chunk_id
        if (
            ref.tenant_id != refs[0].tenant_id
            or ref.project_id != refs[0].project_id
            or ref.knowledge_space_id != first.knowledge_space_id
            or ref.document_id != first.document_id
            or ref.version_id != first.version_id
            or ref.classification != first.classification
            or versions.setdefault(ref.version_id, ref.chunk_set_id) != ref.chunk_set_id
            or key in seen
        ):
            raise DomainError(ErrorCode.ACL_DENIED, "证据范围重复或冲突")
        seen.add(key)

    statement = text(
        """
        SELECT s.id,s.tenant_id,s.project_id,s.document_id,s.version_id,s.clean_id,
               s.clean_digest,s.classification,s.strategy,s.strategy_digest,s.schema_version,
               s.parent_count,s.child_count,r.parse_id,r.rule_version,
               m.source_ref,m.space_id,m.format
    """
        + _REQUEST
        + """
        JOIN chunk_set s ON s.id=q.chunk_set_id AND s.tenant_id=q.tenant_id
          AND s.project_id=q.project_id AND s.document_id=q.document_id
          AND s.version_id=q.version_id AND s.classification=q.classification
        JOIN clean_revision r ON r.id=s.clean_id AND r.result_digest=s.clean_digest
          AND r.tenant_id=s.tenant_id AND r.project_id=s.project_id
          AND r.document_id=s.document_id AND r.version_id=s.version_id
        CROSS JOIN LATERAL jsonb_to_record(r.clean_ir)
          AS m(source_ref text,space_id text,format text,classification text)
        WHERE m.space_id=CAST(q.knowledge_space_id AS text) AND m.classification=s.classification
    """
    )
    found: dict[UUID, _Set] = {}
    try:
        for row in conn.execute(statement, _params(unique.values())).mappings():
            origin = ChunkOrigin.model_validate({k: row[k] for k in ChunkOrigin.model_fields})
            strategy = origin.strategy.storage_json()
            if (
                origin.identity() != row["id"]
                or row["strategy"] != json.loads(strategy)
                or row["strategy_digest"] != digest(strategy)
                or row["id"] in found
            ):
                raise ValueError("集合身份不一致")
            found[row["id"]] = _Set(origin, row["parent_count"], row["child_count"])
    except (KeyError, TypeError, ValueError):
        raise DomainError(ErrorCode.RECOVERY_REQUIRED, "证据集合来源损坏") from None
    if found.keys() != unique.keys():
        raise DomainError(ErrorCode.ACL_DENIED, "无法核对证据所属版本")
    if any(ref.ordinal > found[ref.chunk_set_id].children for ref in refs):
        raise DomainError(ErrorCode.RECOVERY_REQUIRED, "证据序号超出登记范围")
    return found


_CHUNKS = (
    _REQUEST
    + """
    JOIN chunk c ON c.chunk_set_id=q.chunk_set_id AND c.tenant_id=q.tenant_id
      AND c.project_id=q.project_id AND c.document_id=q.document_id
      AND c.version_id=q.version_id AND c.classification=q.classification
"""
)
_CHILD = """
      AND c.chunk_id=q.chunk_id AND c.kind='child' AND c.parent_id=q.parent_id
      AND c.ordinal=q.ordinal AND c.content_hash=q.content_hash
"""
_PARENT = """
      AND c.chunk_id=q.parent_id AND c.kind='parent' AND c.parent_id IS NULL
"""


def read_children(conn: Connection, refs: _Refs) -> tuple[str, ...]:
    """按候选原顺序返回重排需要的子片原字面。

    仅查询子片正文和校验字段，父块、标题及定位均不进入重排输入。
    任一子片缺失时整批中止，防止模型响应索引错配到其他原版。
    """
    if not _origins(conn, refs):
        return ()
    statement = text(
        """
        SELECT c.chunk_set_id,c.chunk_id,c.body,c.token_count,c.content_hash
    """
        + _CHUNKS
        + _CHILD
    )
    bodies: dict[_Key, str] = {}
    for row in conn.execute(statement, _params(refs)):
        key = row.chunk_set_id, row.chunk_id
        if (
            key in bodies
            or not row.body.strip()
            or not 1 <= row.token_count <= 8192
            or count(row.body) != row.token_count
            or digest(row.body) != row.content_hash
        ):
            raise DomainError(ErrorCode.RECOVERY_REQUIRED, "重排子片正文损坏")
        bodies[key] = row.body
    keys = tuple((r.chunk_set_id, r.chunk_id) for r in refs)
    if bodies.keys() != set(keys):
        raise DomainError(ErrorCode.RECOVERY_REQUIRED, "重排子片引用不完整")
    return tuple(bodies[key] for key in keys)


def _locations(block: ChildChunk | ParentChunk, origin: ChunkOrigin) -> None:
    """复核命中片段适用的版式及字段定位规则。

    清洗后的文本可能合并换行。公式和缓存值不套用文字清洗映射，
    其片内值必须覆盖整个字段，偏移直接沿用原值。
    """
    for span in block.spans:
        if (
            span.order > MAX_BLOCKS
            or not span.locator.strip()
            or not span.locator.isprintable()
            or (origin.format == "pdf") != (span.page is not None)
            or (span.page is not None and span.page > MAX_PAGES)
            or (origin.format in ("csv", "txt", "md") and span.line is None)
            or (span.sheet is not None and origin.format != "xlsx")
            or (
                origin.format == "xlsx" and span.cell is not None and not (span.sheet or "").strip()
            )
            or (span.cell is not None and (span.cell > MAX_CELLS or span.clean_start != 0))
            or (span.field != "text" and (span.raw_start != 0 or span.raw_end != span.clean_end))
        ):
            raise ValueError("片段定位与原件格式不符")
        if span.bbox is not None:
            x, y, right, bottom = span.bbox
            if right < x or bottom < y:
                raise ValueError("原件坐标倒置")


def _blocks[T: (ChildChunk, ParentChunk)](
    conn: Connection,
    refs: dict[_Key, EvidenceRef],
    sets: dict[UUID, _Set],
    model: type[T],
    budget: _Budget,
) -> dict[_Key, T]:
    """按精确键恢复单层块并重算含全部定位、标题和警告的编号。

    读取端以小批游标限制宽表记录的缓存，按实际序列化量控制定位开销。
    父块通过已核对的子片引用定位，空授权集合不得发起无条件查询。
    """
    if not refs:
        return {}
    parent = model is ParentChunk
    statement = text(
        """
        SELECT c.chunk_set_id,c.chunk_id,c.kind,c.ordinal,c.parent_id,c.token_count,
               c.body AS text,c.content_hash,c.locator AS spans,c.headings,c.warnings
    """
        + _CHUNKS
        + (_PARENT if parent else _CHILD)
    )
    found: dict[_Key, T] = {}
    try:
        with conn.execute(
            statement, _params(refs.values()), execution_options={"yield_per": 4}
        ) as rows:
            for row in rows.mappings():
                block = model.model_validate(row)
                key = block.chunk_set_id, block.chunk_id
                scope = sets[block.chunk_set_id]
                policy = scope.origin.strategy
                limit = policy.parent_tokens if parent else policy.child_tokens
                if (
                    key in found
                    or key not in refs
                    or block.ordinal > (scope.parents if parent else scope.children)
                    or (block.token_count > limit) != ("OVERSIZE" in block.warnings)
                ):
                    raise ValueError("切片记录与集合不符")
                budget.add(block)
                _locations(block, scope.origin)
                found[key] = block
        if found.keys() != refs.keys():
            raise ValueError("切片记录缺失")
    except (KeyError, TypeError, ValueError):
        raise DomainError(ErrorCode.RECOVERY_REQUIRED, "证据切片或定位损坏") from None
    return found


def _contained(child: ChildChunk, parent: ParentChunk) -> None:
    """以真实块序和物理单元格为键，验证选中子片在父块中的来源和字面。

    只拿到部分子片时不能要求它们覆盖整个父块。重叠正文允许截取区间，
    表格字段及同一物理行必须完整，跨页重用表头仍保留原位置。
    """
    if child.chunk_set_id != parent.chunk_set_id or child.parent_id != parent.chunk_id:
        raise DomainError(ErrorCode.RECOVERY_REQUIRED, "父子切片归属冲突")
    fields = {(s.order, s.cell): (i, s) for i, s in enumerate(parent.spans)}
    row_sizes = Counter((s.order, s.row) for s in parent.spans if s.row is not None)
    selected = Counter((s.order, s.row) for s in child.spans if s.row is not None)
    if any(row_sizes[k] != n for k, n in selected.items()):
        raise DomainError(ErrorCode.RECOVERY_REQUIRED, "子片表格行不完整")
    previous = -1
    for span in child.spans:
        record = fields.get((span.order, span.cell))
        if record is None:
            raise DomainError(ErrorCode.RECOVERY_REQUIRED, "子片缺少父块出处")
        index, source = record
        left = span.clean_start - source.clean_start
        right = source.clean_end - span.clean_end
        if (
            index <= previous
            or span.location() != source.location()
            or left < 0
            or right < 0
            or span.raw_start - source.raw_start < left
            or source.raw_end - span.raw_end < right
            or (left == 0 and span.raw_start != source.raw_start)
            or (right == 0 and span.raw_end != source.raw_end)
            or (span.cell is not None and (left or right))
            or parent.text[source.start + left : source.end - right]
            != child.text[span.start : span.end]
        ):
            raise DomainError(ErrorCode.RECOVERY_REQUIRED, "父子切片位置或正文不一致")
        previous = index


def read_evidence(
    conn: Connection, refs: _Refs, *, authorize_parent: _Authorize
) -> tuple[EvidencePair, ...]:
    """在重排后按选中顺序交付已校验子片和获准回填的父块。

    每个子片分别检查父块权限。只有明确拒绝才跳过该父块，权限端口故障、
    同一父块的冲突决定以及已授权记录缺失均中止整次交付。
    """
    sets = _origins(conn, refs)
    budget = _Budget()
    selected = {(r.chunk_set_id, r.chunk_id): r for r in refs}
    children = _blocks(conn, selected, sets, ChildChunk, budget)
    decisions: dict[_Key, bool] = {}
    allowed: dict[_Key, EvidenceRef] = {}
    for ref in refs:
        key = ref.chunk_set_id, ref.parent_id
        # 权限依赖故障必须阻断交付，不能吞掉审批错误或透出底层异常详情。
        try:
            decision = authorize_parent(conn, ref)
        except DomainError:
            raise
        except Exception:
            raise DomainError(ErrorCode.DEPENDENCY_UNAVAILABLE, "父块授权不可用") from None
        if type(decision) is not bool or decisions.setdefault(key, decision) != decision:
            raise DomainError(ErrorCode.ACL_DENIED, "父块权限无法确认")
        if decision:
            allowed[key] = ref

    # 所有权限决定均已取得，才按批准的父编号回读。拒绝的父块不会进入查询。
    parents = _blocks(conn, allowed, sets, ParentChunk, budget)
    result = []
    for ref in refs:
        origin = sets[ref.chunk_set_id].origin
        child = children[ref.chunk_set_id, ref.chunk_id]
        parent = parents.get((ref.chunk_set_id, ref.parent_id))
        if parent is not None:
            _contained(child, parent)
        result.append(
            EvidencePair(origin.source_ref, origin.parse_id, origin.clean_id, child, parent)
        )
    return tuple(result)
