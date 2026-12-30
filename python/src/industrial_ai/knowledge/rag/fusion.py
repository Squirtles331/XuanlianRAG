"""按固定路由合并原问和改写，并以倒数排名融合授权候选。

不同距离和词法分值不直接相加。同一路中多次出现的子片只贡献一次，
使用精确分数排序，避免浮点累加顺序改变同分候选的先后。
"""

from fractions import Fraction
from uuid import UUID

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.knowledge.rag.contracts import (
    Branch,
    EvidenceCandidate,
    Hit,
    Rank,
    Route,
    Snapshot,
    Source,
)

ROUTES: tuple[Route, ...] = ("dense", "fts", "exact")


def _checked(
    scope: Snapshot,
    branch: Branch,
    seen: dict[UUID, Source],
) -> Branch:
    """核对候选归属、方向和重复项，保留每次召回的原始分值。

    同一编号出现不同父片、摘要或集合时拒绝交付，不按较高分静默覆盖。
    """
    allowed = {b.generation_id: b.chunk_set_id for b in scope.bindings}
    if len(branch.hits) > scope.profile.limit(branch.route):
        raise DomainError(ErrorCode.DOC_LIMIT, "召回通道超过画像上限")
    distance = branch.route == "dense" and scope.metric in ("euclid", "manhattan")
    hits: dict[UUID, Hit] = {}
    ordered = sorted(
        branch.hits, key=lambda h: (h.score if distance else -h.score, h.source.chunk_id)
    )
    for hit in ordered:
        source = hit.source
        if allowed.get(source.generation_id) != source.chunk_set_id:
            raise DomainError(ErrorCode.ACL_DENIED, "候选不在已授权的发布范围内")
        if source != seen.setdefault(source.chunk_id, source):
            raise DomainError(ErrorCode.VERSION_CONFLICT, "子片来源不一致")
        hits.setdefault(source.chunk_id, hit)
    return branch.model_copy(update={"hits": tuple(hits.values())})


def fuse(
    scope: Snapshot,
    branches: tuple[Branch, ...],
    *,
    variants: int,
    degraded: bool,
) -> tuple[tuple[Branch, ...], tuple[EvidenceCandidate, ...]]:
    """对完整的通道和查询组合执行去重和等权 RRF。

    每路采用最佳单次名次，同一名次优先原问，再按子片编号定序。
    同一子片不会因同义词重复出现获得多票。融合总分相同只按子片编号打破平局。
    """
    mode = scope.profile.mode
    if degraded and (mode != "hybrid" or scope.profile.lexical_fallback_ref is None):
        raise DomainError(ErrorCode.APPROVAL_REQUIRED, "画像不允许词法降级")
    routes = (
        ROUTES[1:] if mode == "lexical" or degraded else ROUTES[:1] if mode == "dense" else ROUTES
    )
    expected = {(r, i) for r in routes for i in range(variants)}
    if (
        not 1 <= variants <= scope.profile.max_rewrites + 1
        or len(branches) != len(expected)
        or {(b.route, b.variant) for b in branches} != expected
    ):
        raise DomainError(ErrorCode.RECOVERY_REQUIRED, "召回通道或查询轮次不完整")
    sources: dict[UUID, Source] = {}
    normalized = tuple(
        _checked(scope, b, sources)
        for b in sorted(branches, key=lambda b: (ROUTES.index(b.route), b.variant))
    )
    contributions: dict[UUID, list[Rank]] = {}
    for route in routes:
        best: dict[UUID, tuple[int, int, float]] = {}
        for branch in normalized:
            if branch.route != route:
                continue
            for position, hit in enumerate(branch.hits, 1):
                key = hit.source.chunk_id
                previous = best.get(key)
                if previous is None or (position, branch.variant) < previous[:2]:
                    best[key] = (position, branch.variant, hit.score)
        order = sorted(best, key=lambda key: (best[key][0], best[key][1] != 0, key))
        for rank, key in enumerate(order[: scope.profile.limit(route)], 1):
            raw_rank, index, score = best[key]
            contributions.setdefault(key, []).append(
                Rank(route=route, variant=index, variant_rank=raw_rank, rank=rank, raw_score=score)
            )
    # 只在最终返回时转换浮点展示值。计算时精确比较分母不同的各路贡献。
    totals = {
        key: sum((Fraction(1, scope.profile.rrf_k + r.rank) for r in ranks), Fraction())
        for key, ranks in contributions.items()
    }
    ordered = sorted(totals, key=lambda key: (-totals[key], key))[: scope.profile.merge_limit]
    bindings = {b.generation_id: b for b in scope.bindings}
    return normalized, tuple(
        EvidenceCandidate(
            binding=bindings[sources[key].generation_id],
            source=sources[key],
            rank=rank,
            score=float(totals[key]),
            contributions=tuple(contributions[key]),
        )
        for rank, key in enumerate(ordered, 1)
    )
