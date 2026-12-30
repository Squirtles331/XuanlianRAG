"""按已授权的子片与可选父片选择证据，保留实际来源。

只有重排入选的至多十个子片参与组合。正文只在当前调用中暂存，
不跨用户缓存、不为满足预算截断数值、表格、单位或引用区间。
"""

from dataclasses import dataclass
from hashlib import sha256
from itertools import product
from uuid import UUID

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.knowledge.rag.contracts import (
    Citation,
    EvidenceBudget,
    Passage,
    RankedHit,
    Snapshot,
)


@dataclass(frozen=True, slots=True, repr=False)
class Piece:
    """一份已在主库和原版上核实的完整片段。

    正文与定位分离，便于同一段文字保留多个实际来源且只计费一次。
    """

    text: str
    citation: Citation


@dataclass(frozen=True, slots=True, repr=False)
class Options:
    """单个命中可以交付的子片和经独立授权的父片。

    父片缺席不表示父片为空，不能尝试由相邻子片重建不可见内容。
    """

    child: Piece
    parent: Piece | None


def _check(scope: Snapshot, hit: RankedHit, piece: Piece, *, parent: bool) -> None:
    """核对返回片段的实际身份和映射关系，不信任位置相同的其他记录。

    授权由读取端口负责。这里再次核验父片来自该命中同一原版、集合和代际，
    以及所有引用都能落在真实正文边界内。
    """
    ref = piece.citation
    source = hit.candidate.source
    if (
        ref.tenant_id != scope.tenant_id
        or ref.project_id != scope.project_id
        or (ref.profile_id, ref.profile_version) != (scope.profile_id, scope.profile_version)
        or ref.binding != hit.candidate.binding
        or ref.matches != (hit,)
        or ref.binding.generation_id != source.generation_id
        or ref.binding.chunk_set_id != source.chunk_set_id
        or ref.kind != ("parent" if parent else "child")
        or ref.chunk_id != (source.parent_id if parent else source.chunk_id)
    ):
        raise DomainError(ErrorCode.ACL_DENIED, "证据来源超出当前授权命中")
    raw = piece.text.encode()
    if (
        not raw
        or len(raw) > 8192
        or sha256(raw).hexdigest() != ref.content_hash
        or (
            not parent
            and (ref.content_hash != source.content_hash or ref.ordinal != source.ordinal)
        )
        or ref.spans[0].start != 0
        or ref.spans[-1].end != len(piece.text)
        or any(
            not 0 <= s.start <= s.end <= len(piece.text)
            or s.end - s.start != s.clean_end - s.clean_start
            or s.raw_end - s.raw_start < s.end - s.start
            for s in ref.spans
        )
    ):
        raise DomainError(ErrorCode.CITATION_INVALID, "回填字面或引用边界已改变")


def _variants(
    scope: Snapshot,
    hits: tuple[RankedHit, ...],
    options: tuple[Options, ...],
) -> tuple[tuple[tuple[Piece, ...], ...], ...]:
    """按真实父块分组，合并同一父块命中的多个子片和名次。

    每组可以返回一个父片，或若干独立子片，不能把两者同时计入。
    同一父块的多个读取回执必须完全一致。
    """
    if not 1 <= len(hits) <= 10 or len(hits) != len(options):
        raise DomainError(ErrorCode.RECOVERY_REQUIRED, "回填结果与重排名次数量不符")
    groups: dict[tuple[UUID, UUID], list[Options]] = {}
    for hit, option in zip(hits, options, strict=True):
        _check(scope, hit, option.child, parent=False)
        source = hit.candidate.source
        if option.parent is not None:
            if scope.profile.rerank is None or not scope.profile.rerank.fill_parents:
                raise DomainError(ErrorCode.ACL_DENIED, "当前画像禁止父片回填")
            _check(scope, hit, option.parent, parent=True)
            child, parent = option.child.citation, option.parent.citation
            if (child.source_ref, child.parse_id, child.clean_id, child.classification) != (
                parent.source_ref,
                parent.parse_id,
                parent.clean_id,
                parent.classification,
            ):
                raise DomainError(ErrorCode.CITATION_INVALID, "父子片处理版本不符")
        groups.setdefault((source.generation_id, source.parent_id), []).append(option)

    # 同一父块的可行选择为各个子片子集和一个整父片，最多 2^n+1 种。
    # 所有组的笛卡尔积至多 3^10，不进行无界搜索。
    choices: list[tuple[tuple[Piece, ...], ...]] = []
    for group in groups.values():
        children = tuple(x.child for x in group)
        subsets = [
            tuple(c for j, c in enumerate(children) if mask & (1 << j))
            for mask in range(1 << len(group))
        ]
        first = group[0].parent
        for option in group[1:]:
            other = option.parent
            if (first is None) != (other is None) or (
                first is not None
                and other is not None
                and (
                    first.text != other.text
                    or first.citation
                    != other.citation.model_copy(update={"matches": first.citation.matches})
                )
            ):
                raise DomainError(ErrorCode.RECOVERY_REQUIRED, "同一父片的回填回执不一致")
        if first is not None:
            matches = tuple(c.citation.matches[0] for c in children)
            subsets.append(
                (Piece(first.text, first.citation.model_copy(update={"matches": matches})),)
            )
        choices.append(tuple(subsets))
    return tuple(choices)


def _mentions(text: str, term: str) -> bool:
    """按字面核对必要条件，避免把型号、年份和数值前缀误判为完整覆盖。

    这里只判定文字出现，不执行正则、单位换算或语义推断。
    """

    def joined(c: str) -> bool:
        """识别编号和量值内部可连接的字符。

        中文句子允许紧邻字面，不要求人工插入空格。
        """
        return (
            c.isdecimal()
            or "A" <= c <= "Z"
            or "a" <= c <= "z"
            or "Ａ" <= c <= "Ｚ"
            or "ａ" <= c <= "ｚ"
            or c in "_./．／＋+−－‐‑–—×-"
        )

    start = text.find(term)
    while start >= 0:
        end = start + len(term)
        # 点号若结束句子则构成边界，后面仍为型号或小数的一部分时保留连接。
        left = start > 0 and joined(term[0]) and joined(text[start - 1])
        right = end < len(text) and joined(term[-1]) and joined(text[end])
        if left and text[start - 1] in ".．":
            left = start >= 2 and joined(text[start - 2])
        if right and text[end] in ".．":
            right = end + 1 < len(text) and joined(text[end + 1])
        if not left and not right:
            return True
        start = text.find(term, start + 1)
    return False


def _select(
    choices: tuple[tuple[tuple[Piece, ...], ...], ...],
    budget: EvidenceBudget,
) -> tuple[tuple[Piece, ...], tuple[str, ...]]:
    """在预算内选择满足所有必要字面且覆盖命中最多的完整片段组合。

    同等覆盖数优先保留靠前名次，其次优先补足父片。使用位图表示名次、
    字面条件及已计量正文，不在组合循环中重复扫描大段文字。
    """
    costs: dict[str, tuple[int, int, int]] = {}
    stats: dict[UUID, tuple[int, int, int, int, int]] = {}
    by_id: dict[UUID, Piece] = {}
    for group in choices:
        for subset in group:
            for piece in subset:
                ref = piece.citation
                if ref.evidence_id in stats:
                    if by_id[ref.evidence_id] != piece:
                        raise DomainError(ErrorCode.CITATION_INVALID, "同一证据号对应不同来源")
                    continue
                by_id[ref.evidence_id] = piece
                if piece.text not in costs:
                    covered = sum(
                        1 << i
                        for i, t in enumerate(budget.required_terms)
                        if _mentions(piece.text, t)
                    )
                    costs[piece.text] = (1 << len(costs), len(piece.text.encode()), covered)
                ranks = sum(1 << (10 - hit.rank) for hit in ref.matches)
                stats[ref.evidence_id] = (
                    *costs[piece.text],
                    ranks,
                    ranks if ref.kind == "parent" else 0,
                )
    required = (1 << len(budget.required_terms)) - 1
    best: tuple[Piece, ...] = ()
    score = (0, 0, 0, 0)
    feasible = False
    for combination in product(*choices):
        seen = used = terms = ranks = parents = 0
        for subset in combination:
            for piece in subset:
                bit, size, coverage, matched, filled = stats[piece.citation.evidence_id]
                if not seen & bit:
                    seen |= bit
                    used += size
                    terms |= coverage
                ranks |= matched
                parents |= filled
        if not ranks or terms != required:
            continue
        feasible = True
        if used > budget.token_limit:
            continue
        value = (ranks.bit_count(), ranks, parents.bit_count(), parents)
        if value > score:
            score = value
            best = tuple(piece for subset in combination for piece in subset)
    if not best:
        return (), ("EVIDENCE_BUDGET_EXCEEDED" if feasible else "REQUIRED_TERMS_MISSING",)
    return best, ()


def assemble(
    scope: Snapshot,
    hits: tuple[RankedHit, ...],
    options: tuple[Options, ...],
    budget: EvidenceBudget,
) -> tuple[tuple[Passage, ...], tuple[str, ...]]:
    """按实际正文去重，并按最靠前的贡献名次交付引用。

    仅完全相同的正文共享字节。不同版本的冲突、重叠片段以及相邻单元格
    保留各自的原始定位，不按相似度覆盖。
    """
    choices = _variants(scope, hits, options)
    selected, issues = _select(choices, budget)
    warnings = list(issues)
    policy = scope.profile.rerank
    if policy is not None and policy.fill_parents and any(o.parent is None for o in options):
        warnings.append("PARENT_NOT_AUTHORIZED")
    if selected and sum(len(p.citation.matches) for p in selected) < len(hits):
        warnings.append("EVIDENCE_BUDGET_LIMIT")
    if any(
        p.citation.kind == "child" and options[p.citation.matches[0].rank - 1].parent is not None
        for p in selected
    ):
        warnings.append("PARENT_BUDGET_LIMIT")
    grouped: dict[str, list[Citation]] = {}
    for part in sorted(selected, key=lambda p: p.citation.matches[0].rank):
        grouped.setdefault(part.text, []).append(part.citation)
    levels = {"D1_public": 1, "D2_internal": 2, "D3_restricted": 3}
    return tuple(
        Passage(
            text=text,
            content_hash=refs[0].content_hash,
            token_count=len(text.encode()),
            classification=max((r.classification for r in refs), key=levels.__getitem__),
            citations=tuple(refs),
        )
        for text, refs in grouped.items()
    ), tuple(warnings)
