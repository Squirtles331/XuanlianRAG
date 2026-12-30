"""有限虚构文档的词法检索与来源回查。

目的：从真实文件原文产生片段；约束：先授权后匹配且有时限；边界：不调用模型或网络。
"""

import json
import re
import time
import unicodedata
from dataclasses import dataclass
from pathlib import Path

from pydantic import Field, StrictInt, ValidationError

from industrial_ai.kb_slice.errors import SliceError
from industrial_ai.kb_slice.models import DataModel, Segment, Source
from industrial_ai.kb_slice.registry import UUID_PATTERN, unique_object

SAMPLE_PATH = Path(__file__).with_name("sample_corpus.json")
RETRIEVAL_SECONDS = 4.0


class CatalogSpace(DataModel):
    """文档目录库信息。

    目的：提供真实目录名称；约束：名称有界；边界：可见性来自私有登记。
    """

    kbId: str = Field(pattern=UUID_PATTERN)
    name: str = Field(min_length=1, max_length=120)


class Chunk(DataModel):
    """原文的闭区间行号。

    目的：避免存储伪造摘录；约束：行号为正整数；边界：载入时验证区间。
    """

    chunkId: str = Field(pattern=UUID_PATTERN)
    startLine: StrictInt = Field(ge=1)
    endLine: StrictInt = Field(ge=1)


class Document(DataModel):
    """不可变版本的样例文档。

    目的：保留完整原始行；约束：单次载入有界；边界：无企业审批声明。
    """

    documentId: str = Field(pattern=UUID_PATTERN)
    kbId: str = Field(pattern=UUID_PATTERN)
    version: StrictInt = Field(ge=1)
    title: str = Field(min_length=1, max_length=120)
    lines: tuple[str, ...] = Field(min_length=1, max_length=4096)
    chunks: tuple[Chunk, ...] = Field(min_length=1, max_length=256)


class Corpus(DataModel):
    """有限样例文档快照。

    目的：定义检索源；约束：每库片数另行检查；边界：文件失效即依赖不可用。
    """

    notice: str
    spaces: tuple[CatalogSpace, ...] = Field(max_length=64)
    documents: tuple[Document, ...] = Field(max_length=256)


@dataclass(frozen=True)
class CorpusView:
    """已核验的来源索引。

    目的：按库和片段查真实正文；约束：不含身份；边界：调用者必须先过滤 ACL。
    """

    names: dict[str, str]
    chunks: dict[tuple[str, str], Segment]


def load_corpus(path: Path) -> CorpusView:
    """读取原文并核验片段、版本及容量。

    目的：每次回查都基于当前文件；约束：最多八兆字节；边界：不保留失效旧副本。
    """
    try:
        with path.open("rb") as stream:
            raw = stream.read(8_388_609)
        if len(raw) > 8_388_608:
            raise ValueError("corpus too large")
        model = Corpus.model_validate(json.loads(raw, object_pairs_hook=unique_object))
        names = {s.kbId: s.name for s in model.spaces}
        if len(names) != len(model.spaces):
            raise ValueError("duplicate space")
        chunks: dict[tuple[str, str], Segment] = {}
        seen_documents: set[str] = set()
        seen_chunks: set[str] = set()
        for document in model.documents:
            if document.kbId not in names or document.documentId in seen_documents:
                raise ValueError("invalid document")
            seen_documents.add(document.documentId)
            for chunk in document.chunks:
                if chunk.chunkId in seen_chunks or not chunk.startLine <= chunk.endLine <= len(
                    document.lines
                ):
                    raise ValueError("invalid chunk")
                seen_chunks.add(chunk.chunkId)
                text = "\n".join(document.lines[chunk.startLine - 1 : chunk.endLine])
                chunks[document.kbId, chunk.chunkId] = Segment(
                    text=text,
                    source=Source(
                        documentId=document.documentId,
                        documentVersion=document.version,
                        chunkId=chunk.chunkId,
                        locator=f"{document.title}:L{chunk.startLine}-L{chunk.endLine}",
                    ),
                )
        if any(sum(kb == s for kb, _ in chunks) > 256 for s in names):
            raise ValueError("too many chunks")
        return CorpusView(names, chunks)
    except (OSError, ValueError, ValidationError, RecursionError) as exc:
        raise SliceError("UPSTREAM_UNAVAILABLE") from exc


def lexical_terms(question: str) -> frozenset[str]:
    """生成确定性的词法项。

    目的：支持中文连续二字和型号检索；约束：不做语义推断；边界：单字查询允许单字匹配。
    """
    normalized = unicodedata.normalize("NFKC", question).casefold()
    terms: set[str] = set()
    for term in re.findall(r"[\u3400-\u9fff]+|[a-z0-9]+(?:[-_][a-z0-9]+)*", normalized):
        if re.fullmatch(r"[\u3400-\u9fff]+", term) and len(term) > 1:
            terms.update(term[i : i + 2] for i in range(len(term) - 1))
        else:
            terms.add(term)
    return frozenset(terms)


def retrieve(
    corpus: CorpusView, kb_id: str, source_ids: frozenset[str], question: str, top_k: int
) -> tuple[Segment, ...]:
    """仅在已授权片段中有界词法抽取。

    目的：产生可复核排名；约束：正命中、稳定片段次序且四秒预算；边界：零命中返回空元组。
    """
    deadline = time.monotonic() + RETRIEVAL_SECONDS
    terms = lexical_terms(question)
    ranked: list[tuple[int, str, Segment]] = []
    for source_id in sorted(source_ids):
        if time.monotonic() >= deadline:
            raise SliceError("UPSTREAM_TIMEOUT")
        segment = corpus.chunks.get((kb_id, source_id))
        if segment is None:
            raise SliceError("UPSTREAM_UNAVAILABLE")
        normalized = unicodedata.normalize("NFKC", segment.text).casefold()
        score = sum(term in normalized for term in terms)
        if score:
            ranked.append((-score, source_id, segment))
    ranked.sort(key=lambda item: (item[0], item[1]))
    return tuple(item[2] for item in ranked[:top_k])
