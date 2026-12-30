"""受权问答历史的单片回查。

读取者必须先按原版、集合和片号核实当前权限。历史回查不读取整套父子片，
不依赖旧向量投影或历史运行的授权。
"""

from uuid import UUID

from sqlalchemy import Connection, text

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.knowledge.chunking.contracts import ChildChunk, ParentChunk


def read_quoted_chunk(
    conn: Connection,
    *,
    tenant_id: UUID,
    project_id: UUID,
    document_id: UUID,
    version_id: UUID,
    chunk_set_id: UUID,
    chunk_id: UUID,
    content_hash: str,
) -> str:
    """在已授权事务内回查唯一的历史片段，重新计算正文摘要和含位置的编号。

    结构或字面不匹配时停止展示。即使其他版本中恰好出现相同句子也不替换。
    """
    row = (
        conn.execute(
            text("""
            SELECT chunk_set_id,chunk_id,kind,ordinal,parent_id,token_count,body AS text,
                   content_hash,locator AS spans,headings,warnings
            FROM chunk WHERE tenant_id=:tenant AND project_id=:project AND document_id=:document
              AND version_id=:version AND chunk_set_id=:collection AND chunk_id=:chunk
              AND content_hash=:digest FOR SHARE
        """),
            {
                "tenant": tenant_id,
                "project": project_id,
                "document": document_id,
                "version": version_id,
                "collection": chunk_set_id,
                "chunk": chunk_id,
                "digest": content_hash,
            },
        )
        .mappings()
        .one_or_none()
    )
    if row is None:
        raise DomainError(ErrorCode.EVIDENCE_REVOKED, "历史引文已不可用")
    try:
        model = ParentChunk if row["kind"] == "parent" else ChildChunk
        return model.model_validate(row).text
    except (ValueError, TypeError):
        raise DomainError(ErrorCode.CITATION_INVALID, "历史引文无法回查") from None
