"""在已授权的原版代际内检索并回查真实子片。

主库词法与精确检索使用固定 SQL 和独立值绑定，向量结果另按原版、子片、
投递和实际向量核验。本模块只返回引用及分值，不传递正文或源存储位置。
"""

import json
import re
from collections.abc import Iterable, Sequence
from itertools import batched
from typing import Any
from uuid import UUID

from sqlalchemy import Connection, Row, text

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.knowledge.indexing.contracts import (
    EmbeddingSpace,
    IndexGeneration,
    PointPayload,
    VectorPoint,
)
from industrial_ai.knowledge.indexing.inventory import equivalent, in_scope, originals
from industrial_ai.knowledge.indexing.reconcile import payload

type Scores = tuple[tuple[PointPayload, float], ...]

# 检索的起点是逐项经过目录核准的代际编号。即使调用方提供了过期快照，
# 也必须在相同语句中复核精确绑定、审批、撤销、保留期和投递状态。
_SCOPE = """
    FROM index_generation g
    JOIN generation_binding b ON b.generation_id=g.id
    JOIN document_version v ON v.id=g.version_id AND v.document_id=g.document_id
       AND v.generation_id=g.id AND v.approval_id=b.approval_id
       AND v.tenant_id=g.tenant_id AND v.project_id=g.project_id
    JOIN document d ON d.id=v.document_id AND d.space_id=g.knowledge_space_id
    JOIN projection_delivery p ON p.generation_id=g.id AND p.chunk_set_id=g.chunk_set_id
    JOIN chunk c ON c.chunk_set_id=p.chunk_set_id AND c.chunk_id=p.chunk_id
    WHERE g.id=ANY(:generations) AND g.tenant_id=:tenant AND g.project_id=:project
       AND g.space_id=:space AND g.state='VERIFIED' AND d.deleted_at IS NULL
       AND v.state='PUBLISHED' AND v.classification=g.classification
       AND v.retain_until>clock_timestamp()
       AND NOT EXISTS(SELECT 1 FROM projection_tombstone t WHERE t.version_id=v.id)
       AND p.state='DELIVERED' AND c.kind='child' AND c.content_hash=p.content_hash
       AND c.ordinal=p.ordinal AND c.parent_id=p.parent_id
"""

# PostgreSQL simple 词典不能为中文长串推测语义边界。中文词只使用发布
# 词典切出的字面或连续原串，保留带连字符的型号及标准号的精确条件。
_CJK = re.compile(r"[\u3400-\u9fff]")
_EDGE = re.compile(r"[0-9A-Za-zＡ-Ｚａ-ｚ０-９]")
_BOUNDARY = r"[^0-9A-Za-zＡ-Ｚａ-ｚ０-９_./．／＋+−－‐‑–—×-]"


def _literal(value: str) -> str:
    """只允许由受限字面产生的固定边界，拒绝把型号前缀当作完整设备号。

    例如 A-10 不能命中 A-100，数值不能命中更长的小数或负值。
    中文句子中的型号前后无需空格。所有正则元字符均作为普通数据转义。
    """
    left = f"(^|{_BOUNDARY})" if _EDGE.fullmatch(value[0]) else ""
    right = f"($|{_BOUNDARY}|[.．]($|[[:space:]]))" if _EDGE.fullmatch(value[-1]) else ""
    return left + re.escape(value) + right


def _scope(space: EmbeddingSpace, generations: Sequence[IndexGeneration]) -> dict[str, object]:
    """校验调用层提供的有限代际白名单，空集合永不退回全库。

    每个查询只有一个项目和向量空间。版本及访问授权还由上层实时核实。
    """
    if not 1 <= len(generations) <= 128:
        raise DomainError(ErrorCode.ACL_DENIED, "未提供有限的检索范围")
    first = generations[0]
    if first.space_id != space.space_id:
        raise DomainError(ErrorCode.EMBED_SPACE_MISMATCH, "检索范围不属于当前向量空间")
    identifiers = {g.generation_id for g in generations}
    if len(identifiers) != len(generations) or any(
        (g.tenant_id, g.project_id, g.space_id)
        != (first.tenant_id, first.project_id, first.space_id)
        or g.state != "VERIFIED"
        for g in generations
    ):
        raise DomainError(ErrorCode.VERSION_CONFLICT, "检索范围存在不兼容的代际")
    return dict(
        generations=sorted(identifiers),
        tenant=first.tenant_id,
        project=first.project_id,
        space=first.space_id,
    )


def search_text(
    conn: Connection,
    space: EmbeddingSpace,
    generations: Sequence[IndexGeneration],
    *,
    query: str,
    terms: tuple[str, ...],
    protected: tuple[str, ...],
    exact: bool,
    limit: int,
) -> Scores:
    """全文走已登记词法表示，精确分支按连续原字面和受保护条件独立计分。

    词法通道对中文使用受权字面的连续匹配补足未切分的长词。精确通道
    优先完整问题，额外统计命中的不同约束，不拼接用户 SQL 或 tsquery。
    """
    params = _scope(space, generations)
    if (
        not 1 <= limit <= 40
        or not query.strip()
        or len(query) > 2048
        or len(terms) > 32
        or len(protected) > 128
        or any(not v or len(v) > 256 for v in (*terms, *protected))
    ):
        raise DomainError(ErrorCode.DOC_LIMIT, "检索字面或数量超限")
    values = tuple(dict.fromkeys((query.strip(), *protected) if exact else terms))
    if not values:
        return ()
    # 传入 JSON 字节，避免 SQL 字面、错误或审计中记录用户问题。
    # 只有后台生成的固定正则边界可以执行；先做普通子串预筛。
    # 完整问题也要核对首尾。否则“型号A-10”会把“型号A-100”算成整句命中。
    entries = [
        dict(
            word=w,
            pattern=_literal(w) if exact or w in protected else None,
            chinese=bool(_CJK.search(w)),
            whole=exact and w == query.strip(),
        )
        for w in values
    ]
    prefix = """
        WITH words AS MATERIALIZED (
            SELECT word,pattern,chinese,whole,
                CASE WHEN NOT :exact THEN plainto_tsquery('simple'::regconfig,word) END AS q
            FROM jsonb_to_recordset(CAST(convert_from(:terms,'UTF8') AS jsonb))
            AS t(word text,pattern text,chinese boolean,whole boolean)
        ), hits AS (
            SELECT g.id AS generation_id,c.chunk_id,c.parent_id,c.ordinal,c.content_hash,
                p.point_id,p.input_hash,p.lexemes,c.body
    """
    # 仅按固定代码路径选择表达式。全文模式按每个实际命中的字面累计相关度，
    # 精确模式不作大小写转换或单位换算。单词重复出现不重复加分。
    exact_match = """
        ) SELECT h.generation_id,h.chunk_id,h.parent_id,h.ordinal,h.content_hash,
                 h.point_id,h.input_hash,
                 sum(CASE WHEN w.whole THEN 129 ELSE 1 END)::double precision AS score
          FROM hits h JOIN words w ON strpos(h.body,w.word)>0
           AND (w.pattern IS NULL OR h.body ~ w.pattern)
    """
    fts_match = """
        ) SELECT h.generation_id,h.chunk_id,h.parent_id,h.ordinal,h.content_hash,
                 h.point_id,h.input_hash,
                 sum(1.0+ts_rank_cd(h.lexemes,w.q))::double precision AS score
          FROM hits h JOIN words w ON (
            h.lexemes @@ w.q OR (w.chinese AND strpos(h.body,w.word)>0)
          ) AND (w.pattern IS NULL OR h.body ~ w.pattern)
    """
    tail = """
          GROUP BY h.generation_id,h.chunk_id,h.parent_id,h.ordinal,h.content_hash,
                   h.point_id,h.input_hash
          ORDER BY score DESC,h.chunk_id LIMIT :limit
    """
    rows = conn.execute(
        text(prefix + _SCOPE + (exact_match if exact else fts_match) + tail),
        dict(
            **params,
            terms=json.dumps(entries, ensure_ascii=False).encode(),
            exact=exact,
            limit=limit,
        ),
    )
    return _read(rows, space, generations)


def _read(
    rows: Iterable[Row[Any]], space: EmbeddingSpace, generations: Sequence[IndexGeneration]
) -> Scores:
    """逐项还原主库点号并核对输入摘要。

    分数和位置引用不得来自不同的文档、切片或代际。
    """
    by_id = {g.generation_id: g for g in generations}
    hits = []
    for row in rows:
        g = by_id.get(row.generation_id)
        if g is None:
            raise DomainError(ErrorCode.ACL_DENIED, "召回超出许可范围")
        item = payload(g, space, row.chunk_id, row.parent_id, row.ordinal, row.content_hash)
        if item.point_id != row.point_id or item.input_hash != row.input_hash:
            raise DomainError(ErrorCode.RECOVERY_REQUIRED, "主库索引点号冲突")
        hits.append((item, float(row.score)))
    return tuple(hits)


def confirm(
    conn: Connection,
    space: EmbeddingSpace,
    generations: Sequence[IndexGeneration],
    references: tuple[tuple[UUID, UUID], ...],
) -> tuple[PointPayload, ...]:
    """按代际与子片二元组复核全部可见的排名引用。

    交付前核实实际正文摘要和词法表示。单路最多四次查询，每次至多四十个子片，
    空结果不发起无条件查询，任一引用缺失都拒绝交付。
    """
    params = _scope(space, generations)
    if not references:
        return ()
    if len(references) > 480:
        raise DomainError(ErrorCode.DOC_LIMIT, "待核对的子片超限")
    statement = (
        """
        SELECT g.id AS generation_id,c.chunk_id,c.parent_id,c.ordinal,c.content_hash,
               p.point_id,p.input_hash,0::double precision AS score
    """
        + _SCOPE
        + """
        AND c.chunk_id=ANY(:chunks)
        AND p.lexemes=to_tsvector('simple'::regconfig,c.body)
        AND c.content_hash=encode(sha256(convert_to(c.body,'UTF8')),'hex')
    """
    )
    params["chunks"] = [chunk for _, chunk in references]
    hits = _read(conn.execute(text(statement), params), space, generations)
    if {(p.generation_id, p.chunk_id) for p, _ in hits} != set(references):
        raise DomainError(ErrorCode.RECOVERY_REQUIRED, "检索子片或索引状态已改变")
    return tuple(p for p, _ in hits)


def verify_dense(
    conn: Connection,
    space: EmbeddingSpace,
    generations: Sequence[IndexGeneration],
    points: Sequence[VectorPoint],
) -> None:
    """交付前按本次实际命中的编号回查子片和完整主库向量。

    不接受仅靠目标端声明的内容摘要。余弦向量按空间口径比对，任何
    漂移均阻断整路，不把主库损坏或越权降级为词法成功。
    """
    _scope(space, generations)
    allowed = {g.generation_id: g for g in generations}
    grouped: dict[UUID, dict[UUID, VectorPoint]] = {}
    for point in points:
        gen = allowed.get(point.payload.generation_id)
        if gen is None:
            raise DomainError(ErrorCode.ACL_DENIED, "稠密结果超出授权范围")
        in_scope(gen, space, point.payload)
        seen = grouped.setdefault(gen.generation_id, {})
        if seen.setdefault(point.point_id, point) != point:
            raise DomainError(ErrorCode.RECOVERY_REQUIRED, "同一向量出现冲突结果")
    for key, entries in grouped.items():
        for group in batched(entries.values(), min(40, 1048576 // space.dimensions), strict=False):
            keys = {p.point_id: p.payload.chunk_id for p in group}
            truth = originals(conn, allowed[key], space, keys, False)
            for point in group:
                expected = truth.get(point.point_id)
                if expected is None or not equivalent(space, expected, point):
                    raise DomainError(ErrorCode.RECOVERY_REQUIRED, "稠密结果与主库回执不符")
