"""只读投影当前会话中已提交、仍有权查看的问答。

运行状态和结果归属仍以 M09 检查点为准。历史输入、输出保留在原受控对象库，
不建立独立会话正文表，不复用旧的模型授权。
"""

from collections.abc import Callable
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import Connection

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.contracts.qa import answer_schema
from industrial_ai.knowledge.catalog.service import Catalog
from industrial_ai.knowledge.chunking.quoted import read_quoted_chunk
from industrial_ai.knowledge.indexing.contracts import IndexOrigin
from industrial_ai.knowledge.indexing.repository import fetch
from industrial_ai.knowledge.indexing.service import Policy, require_policy
from industrial_ai.platform.security.contracts import Action
from industrial_ai.platform.security.pg_access import PgAccess
from industrial_ai.runtime.agent_runtime.contracts import (
    AgentInput,
    AgentResult,
    AgentSession,
    CitationDetail,
    QuestionTurn,
)
from industrial_ai.runtime.agent_runtime.journal import SessionTurn
from industrial_ai.runtime.agent_runtime.schema import validate_payload


@dataclass(frozen=True, slots=True, repr=False)
class HistoryReader:
    """组合根提供本次授权范围内的输出读取、目录及实时策略。

    authorize 需重新核对派生回答、附件、会话记忆、工具返回等来源。
    无法确认原有委派或任何来源已失效时，整轮不再可见。
    """

    catalog: Catalog
    policy: Policy
    read_result: Callable[[PgAccess, UUID], AgentResult]
    authorize: Callable[[Connection, PgAccess, SessionTurn, AgentInput, AgentResult], bool]

    def _version(
        self, conn: Connection, access: PgAccess, session: AgentSession, ref: CitationDetail
    ) -> None:
        """核准仍可读取的原版、对象摘要和当前有效的投影代际。

        历史查询只读取原有版本，不自动迁往后来发布的另一版材料。
        """
        version, _ = self.catalog.retrieval_version(
            conn,
            access,
            session.agent_id,
            ref.document_id,
            ref.version_id,
            ref.generation_id,
            verify_bytes=True,
        )
        if version.classification is None:
            raise DomainError(ErrorCode.DATA_RESTRICTED, "历史资料分级不可用")
        origin = IndexOrigin.model_validate(
            {
                "tenant_id": session.tenant_id,
                "project_id": session.project_id,
                "knowledge_space_id": version.space_id,
                "document_id": ref.document_id,
                "version_id": ref.version_id,
                "chunk_set_id": ref.chunk_set_id,
                "classification": version.classification.value,
            }
        )
        generation, space = fetch(conn, origin, ref.generation_id)
        if generation.state != "VERIFIED":
            raise DomainError(ErrorCode.EVIDENCE_REVOKED, "历史证据代际不可用")
        require_policy(self.policy, conn, origin, session.principal_id, space, "read")

    def project(
        self,
        conn: Connection,
        access: PgAccess,
        session: AgentSession,
        turn: SessionTurn,
        inp: AgentInput,
        result: AgentResult,
    ) -> QuestionTurn:
        """在同一事务重新核准已比对摘要的输入、输出和每份材料。

        输出关联到原问题和原引文，不返回模型原始消息、内部回执或未引用的知识。
        """
        access.authorize(conn, turn.input_ref, Action.READ, turn.input_digest)
        access.authorize(conn, turn.result_ref, Action.READ, turn.result_digest)
        if self.authorize(conn, access, turn, inp, result) is not True:
            raise DomainError(ErrorCode.ACL_DENIED, "问答历史不可见")
        question = inp.payload.get("question")
        data = result.structured_output
        if (
            result.partial
            or result.error is not None
            or result.answer is None
            or data is None
            or not isinstance(question, str)
            or not question.strip()
            or inp.expected_schema != answer_schema()
        ):
            raise DomainError(ErrorCode.RECOVERY_REQUIRED, "历史问答登记不完整")
        validate_payload(data, answer_schema())
        references = [
            (index, citation)
            for index, claim in enumerate(data["claims"])
            for citation in claim["citations"]
        ]
        empty = data["outcome"] == "NO_ANSWER"
        if (
            empty != (not references)
            or empty != (not result.citations)
            or len(references) != len(result.citation_details)
        ):
            raise DomainError(ErrorCode.CITATION_INVALID, "历史引文清单与回答不符")
        versions = set()
        chunks: dict[tuple[UUID, UUID, UUID, UUID, str], str] = {}
        quotes = []
        for (index, entry), ref in zip(references, result.citation_details, strict=True):
            version = (ref.document_id, ref.version_id, ref.generation_id, ref.chunk_set_id)
            if version not in versions:
                self._version(conn, access, session, ref)
                versions.add(version)
            key = (
                ref.document_id,
                ref.version_id,
                ref.chunk_set_id,
                ref.chunk_id,
                ref.content_hash,
            )
            if key not in chunks:
                access.authorize(conn, ref.chunk_id, Action.READ, str(ref.chunk_set_id))
                chunks[key] = read_quoted_chunk(
                    conn,
                    tenant_id=session.tenant_id,
                    project_id=session.project_id,
                    document_id=ref.document_id,
                    version_id=ref.version_id,
                    chunk_set_id=ref.chunk_set_id,
                    chunk_id=ref.chunk_id,
                    content_hash=ref.content_hash,
                )
            body = chunks[key]
            if (
                index != ref.claim_index
                or entry["evidence_id"] != str(ref.evidence_id)
                or entry.get("start") != ref.start
                or entry.get("end") != ref.end
                or ref.end > len(body)
                or body[ref.start : ref.end] != entry["quote"]
            ):
                raise DomainError(ErrorCode.CITATION_INVALID, "历史引文与实际片段不一致")
            quotes.append(entry["quote"])
        return QuestionTurn(
            run_id=turn.run_id,
            result_id=turn.result_ref,
            expected_revision=turn.revision,
            created_at=turn.created_at,
            question=question,
            outcome=data["outcome"],
            answer=result.answer,
            citations=result.citation_details,
            quotes=tuple(quotes),
            warnings=result.warnings,
        )
