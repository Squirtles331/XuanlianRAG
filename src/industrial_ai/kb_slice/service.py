"""运行期知识库用例与原子提交。

目的：单一权威持有设置、历史和回执；约束：所有业务动作先复核身份；边界：重启清空。
"""

import threading
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

from industrial_ai.kb_slice.corpus import SAMPLE_PATH, CorpusView, load_corpus, retrieve
from industrial_ai.kb_slice.errors import SliceError
from industrial_ai.kb_slice.models import Message, Session, Settings, Space
from industrial_ai.kb_slice.registry import Credential, Grant, Registry, authenticate

type Owner = tuple[str, str]
type ReceiptKey = tuple[Owner, str, str, str, str]
type Domain = tuple[Owner, str, str, str]


@dataclass(frozen=True)
class _Receipt:
    fingerprint: str
    result: Session | Message


@dataclass(frozen=True)
class _Cursor:
    domain: Domain
    last: tuple[str, ...]
    expires: float


def _timestamp() -> str:
    """固定精度的 UTC 时间使字符串排序等同时间排序。

    约束：始终保留微秒；边界：同刻记录再按 UUID 排序。
    """
    return datetime.now(UTC).isoformat(timespec="microseconds").replace("+00:00", "Z")


class KnowledgeService:
    """单进程知识库状态权威。

    目的：提供八项冻结用例；约束：单锁保证状态发布原子性；边界：不承诺跨重启持久化。
    """

    def __init__(self, registry_path: Path, corpus_path: Path = SAMPLE_PATH) -> None:
        self.registry_path = registry_path
        self.corpus_path = corpus_path
        self._lock = threading.RLock()
        self._sessions: dict[str, tuple[Owner, Session]] = {}
        self._messages: dict[str, list[Message]] = {}
        self._settings: dict[tuple[Owner, str], Settings] = {}
        self._receipts: dict[ReceiptKey, _Receipt] = {}
        self._pending: set[ReceiptKey] = set()
        self._cursors: dict[str, _Cursor] = {}

    def _snapshot(
        self, authorization: tuple[str, ...], expected: tuple[str, ...]
    ) -> tuple[Registry, Credential, CorpusView]:
        """主体一致后才加载业务目录。

        约束：失败不访问会话和回执；边界：每个操作与最终提交均重新读取登记。
        """
        registry, credential = authenticate(self.registry_path, authorization, expected)
        return registry, credential, load_corpus(self.corpus_path)

    @staticmethod
    def _authorize(
        registry: Registry, credential: Credential, corpus: CorpusView, kb_id: str, action: str
    ) -> tuple[Grant, Space]:
        """从当前登记求库与动作交集。

        约束：不可见与不存在统一；边界：不以客户端字段决定主体。
        """
        grant = next((g for g in credential.grants if g.kbId == kb_id), None)
        state = next((s for s in registry.spaces if s.kbId == kb_id), None)
        if grant is None or "view" not in grant.actions or state is None:
            raise SliceError("NOT_FOUND")
        if kb_id not in corpus.names:
            raise SliceError("UPSTREAM_UNAVAILABLE")
        if action not in grant.actions:
            raise SliceError("FORBIDDEN")
        available = state.status == "AVAILABLE"
        return grant, Space(
            kbId=kb_id,
            name=corpus.names[kb_id],
            status=state.status,
            canAsk=available and "ask" in grant.actions,
            canConfigure=available and "configure" in grant.actions,
        )

    def _session(self, owner: Owner, kb_id: str, session_id: str) -> Session:
        """按可信归属读取会话。

        约束：错误不区分猜测与越权；边界：查不到即终止后续读取。
        """
        record = self._sessions.get(session_id)
        if record is None or record[0] != owner or record[1].kbId != kb_id:
            raise SliceError("NOT_FOUND")
        return record[1]

    @staticmethod
    def _visible(message: Message, grant: Grant, corpus: CorpusView) -> bool:
        """逐段核对当前来源权限及原文版本。

        约束：旧文本不因缓存而继续公开；边界：任一来源失效则整条消息不可见。
        """
        return all(
            segment.source.chunkId in grant.sourceIds
            and corpus.chunks.get((message.kbId, segment.source.chunkId)) == segment
            for segment in message.segments
        )

    @staticmethod
    def _require_sources(grant: Grant, corpus: CorpusView, kb_id: str) -> None:
        """区分无来源权限与授权范围内的真正零命中。

        目的：防止撤权被登记为成功问答；约束：开始和提交前都核验；
        边界：无授权403，登记引用无法解析503，不发布消息或回执。
        """
        if not grant.sourceIds:
            raise SliceError("FORBIDDEN")
        if any((kb_id, source_id) not in corpus.chunks for source_id in grant.sourceIds):
            raise SliceError("UPSTREAM_UNAVAILABLE")

    def _page(
        self,
        items: list[dict[str, Any]],
        domain: Domain,
        keys: tuple[str, ...],
        limit: int,
        cursor: str | None,
        reverse: bool,
    ) -> dict[str, Any]:
        """授权过滤后进行绑定域的键集分页。

        约束：游标仅本运行有效且十五分钟过期；边界：并发新增不会改变旧页末键。
        """
        now = time.monotonic()
        self._cursors = {k: v for k, v in self._cursors.items() if v.expires > now}
        ordered = sorted(items, key=lambda item: tuple(item[k] for k in keys), reverse=reverse)
        if cursor is not None:
            saved = self._cursors.get(cursor)
            if saved is None or saved.domain != domain:
                raise SliceError("BAD_REQUEST")
            ordered = [
                item
                for item in ordered
                if (
                    tuple(item[k] for k in keys) < saved.last
                    if reverse
                    else tuple(item[k] for k in keys) > saved.last
                )
            ]
        page = ordered[:limit]
        next_cursor = None
        if len(ordered) > limit:
            if len(self._cursors) >= 10000:
                raise SliceError("UPSTREAM_UNAVAILABLE")
            next_cursor = uuid4().hex
            self._cursors[next_cursor] = _Cursor(
                domain, tuple(page[-1][k] for k in keys), now + 900
            )
        return {"items": page, "nextCursor": next_cursor}

    def read(
        self,
        operation: str,
        kb_id: str,
        session_id: str,
        authorization: tuple[str, ...],
        expected: tuple[str, ...],
        limit: int = 20,
        cursor: str | None = None,
    ) -> dict[str, Any]:
        """执行五项只读业务操作。

        目的：保留当前授权语义；约束：列表先过滤后分页；边界：默认设置读取不创建记录。
        """
        with self._lock:
            registry, credential, corpus = self._snapshot(authorization, expected)
            owner = credential.owner()
            domain = (owner, operation, kb_id, session_id)
            if operation == "listSpaces":
                spaces = [
                    self._authorize(registry, credential, corpus, g.kbId, "view")[1]
                    for g in credential.grants
                    if "view" in g.actions
                ]
                return self._page(
                    [s.model_dump() for s in spaces], domain, ("kbId",), limit, cursor, False
                )
            grant, space = self._authorize(registry, credential, corpus, kb_id, "view")
            if operation == "getSpace":
                return space.model_dump()
            if operation == "getSettings":
                return self._settings.get((owner, kb_id), Settings(kbId=kb_id)).model_dump()
            if operation == "listSessions":
                rows = [
                    s.model_dump()
                    for o, s in self._sessions.values()
                    if o == owner and s.kbId == kb_id
                ]
                return self._page(rows, domain, ("createdAt", "sessionId"), limit, cursor, True)
            if operation == "listMessages":
                self._session(owner, kb_id, session_id)
                rows = [
                    m.model_dump(mode="json")
                    for m in self._messages[session_id]
                    if self._visible(m, grant, corpus)
                ]
                return self._page(rows, domain, ("createdAt", "messageId"), limit, cursor, True)
            raise SliceError("BAD_REQUEST")

    def save_settings(
        self,
        kb_id: str,
        top_k: int,
        revision: int,
        authorization: tuple[str, ...],
        expected: tuple[str, ...],
    ) -> Settings:
        """原子比较交换个人设置。

        目的：使后续检索可证明采用新版本；约束：同值也增加版本；边界：冲突不写入。
        """
        with self._lock:
            registry, credential, corpus = self._snapshot(authorization, expected)
            _, space = self._authorize(registry, credential, corpus, kb_id, "configure")
            if space.status != "AVAILABLE":
                raise SliceError("SPACE_UNAVAILABLE")
            key = credential.owner(), kb_id
            current = self._settings.get(key, Settings(kbId=kb_id))
            if current.revision != revision:
                raise SliceError("REVISION_CONFLICT")
            saved = Settings(kbId=kb_id, topK=top_k, revision=revision + 1)
            self._settings[key] = saved
            return saved

    def _replay(
        self, key: ReceiptKey, fingerprint: str, grant: Grant, corpus: CorpusView
    ) -> Session | Message | None:
        """身份及动作核对后才读取回执。

        约束：当前来源不可见即拒绝重放；边界：重放不重新检索或消耗容量。
        """
        receipt = self._receipts.get(key)
        if receipt is not None:
            if isinstance(receipt.result, Message) and not self._visible(
                receipt.result, grant, corpus
            ):
                raise SliceError("NOT_FOUND")
            if receipt.fingerprint != fingerprint:
                raise SliceError("IDEMPOTENCY_CONFLICT")
            return receipt.result
        if key in self._pending:
            raise SliceError("REQUEST_IN_PROGRESS")
        return None

    def create_session(
        self,
        kb_id: str,
        idempotency_key: str,
        authorization: tuple[str, ...],
        expected: tuple[str, ...],
    ) -> Session:
        """一次发布新会话与回执。

        目的：防止重复创建；约束：最多五十会话每人每库；边界：已有回执优先于容量检查。
        """
        with self._lock:
            registry, credential, corpus = self._snapshot(authorization, expected)
            grant, space = self._authorize(registry, credential, corpus, kb_id, "ask")
            owner = credential.owner()
            key = (owner, "createSession", kb_id, "", idempotency_key)
            replay = self._replay(key, "", grant, corpus)
            if isinstance(replay, Session):
                return replay
            if space.status != "AVAILABLE":
                raise SliceError("SPACE_UNAVAILABLE")
            if sum(o == owner and s.kbId == kb_id for o, s in self._sessions.values()) >= 50:
                raise SliceError("CAPACITY_LIMIT")
            session = Session(sessionId=str(uuid4()), kbId=kb_id, createdAt=_timestamp())
            self._sessions[session.sessionId] = owner, session
            self._messages[session.sessionId] = []
            self._receipts[key] = _Receipt("", session)
            return session

    def ask(
        self,
        kb_id: str,
        session_id: str,
        question: str,
        idempotency_key: str,
        authorization: tuple[str, ...],
        expected: tuple[str, ...],
    ) -> Message:
        """保留配置快照，检索后复核并一次发布完整消息。

        目的：限制并发与副作用；约束：失败释放占用、撤权阻止提交；边界：无自动重试。
        """
        with self._lock:
            registry, credential, corpus = self._snapshot(authorization, expected)
            grant, space = self._authorize(registry, credential, corpus, kb_id, "ask")
            owner = credential.owner()
            self._session(owner, kb_id, session_id)
            key = owner, "askQuestion", kb_id, session_id, idempotency_key
            replay = self._replay(key, question, grant, corpus)
            if isinstance(replay, Message):
                return replay
            if space.status != "AVAILABLE":
                raise SliceError("SPACE_UNAVAILABLE")
            self._require_sources(grant, corpus, kb_id)
            if len(self._messages[session_id]) >= 100:
                raise SliceError("CAPACITY_LIMIT")
            if len(self._pending) >= 8:
                raise SliceError("CAPACITY_LIMIT", retry_after=1)
            settings = self._settings.get((owner, kb_id), Settings(kbId=kb_id))
            self._pending.add(key)
        try:
            segments = retrieve(corpus, kb_id, grant.sourceIds, question, settings.topK)
            message = Message(
                messageId=str(uuid4()),
                sessionId=session_id,
                kbId=kb_id,
                createdAt=_timestamp(),
                question=question,
                resultStatus="ANSWERED" if segments else "NO_RESULTS",
                appliedTopK=settings.topK,
                settingsRevision=settings.revision,
                segments=segments,
            )
            with self._lock:
                registry, current, corpus = self._snapshot(authorization, expected)
                if current.owner() != owner:
                    raise SliceError("INTERNAL_AUTH_FAILED")
                grant, space = self._authorize(registry, current, corpus, kb_id, "ask")
                if space.status != "AVAILABLE":
                    raise SliceError("SPACE_UNAVAILABLE")
                if not self._visible(message, grant, corpus):
                    raise SliceError("NOT_FOUND")
                self._require_sources(grant, corpus, kb_id)
                if len(self._messages[session_id]) >= 100:
                    raise SliceError("CAPACITY_LIMIT")
                self._messages[session_id].append(message)
                self._receipts[key] = _Receipt(question, message)
            return message
        finally:
            with self._lock:
                self._pending.discard(key)
