"""M22 候选登记、冲突聚合和人工决定。

按项目语义键锁记录，拒绝利用模型输出或时间戳自动选择事实。事务内端口只读
同库已经审批的版本及签核，不允许任何网络调用或自行提交。
"""

import re
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from decimal import Decimal
from hashlib import sha256
from typing import TYPE_CHECKING, Any
from uuid import UUID, uuid4

from sqlalchemy import Connection, Engine, RowMapping, text
from sqlalchemy.exc import SQLAlchemyError

from industrial_ai.contracts.errors import DomainError, ErrorCode, ErrorDetail
from industrial_ai.engines.fact.contracts import (
    CandidateView,
    DictionaryEntry,
    Evidence,
    FactCandidate,
    FactDecision,
    FactRevision,
    Receipt,
    digest,
)
from industrial_ai.platform.security.contracts import Action

if TYPE_CHECKING:
    from industrial_ai.platform.security.pg_access import PgAccess


type DictionaryReader = Callable[[Connection, "PgAccess", FactCandidate], DictionaryEntry]
type EvidenceReader = Callable[[Connection, "PgAccess", FactCandidate, Evidence], str]
type Approval = Callable[[Connection, "PgAccess", UUID, UUID, FactCandidate, FactDecision], bool]

_SCOPE = "tenant_id=:t AND project_id=:p"
_LINK = "USING(tenant_id,project_id,fact_id)"
_EXISTS = """EXISTS (SELECT 1 FROM fact_conflict x
    WHERE x.tenant_id=c.tenant_id AND x.project_id=c.project_id AND x.fact_id=c.fact_id
    AND x.resolved_by IS NULL AND c.candidate_id IN (x.first_id,x.second_id))"""


def now(conn: Connection) -> datetime:
    """按 PG 实时时钟检查来源期限。

    等待行锁的时间不能增加剩余有效期。
    """
    return conn.execute(text("SELECT clock_timestamp()")).scalar_one().astimezone(UTC)


def deny() -> DomainError:
    """越权和缺失一律返回相同信息。

    禁止利用对象号枚举其他项目。
    """
    return DomainError(ErrorCode.ACL_DENIED, "事实不可访问")


def require_literal(item: FactCandidate, quotes: tuple[str, ...]) -> None:
    """提取值与计量单位必须在同一条原文出现。

    M17 读取端仍须核实完整数值边界、主体和语义字段。未知不生成字面依据，
    布尔仅接受明确给出的真或假，不根据资料缺项推断。
    """
    if item.value is None:
        return
    if item.value_type == "decimal":
        unit = r"[ \t]*" + re.escape(item.unit) if item.unit else ""
        # 计量值须完整出现。分组尾数、指数及复合量纲的前缀都不是独立事实。
        # 中文叙述通常不留空格，因此不以单词边界割断前后文。
        literal = (
            r"(?<![\d.±+−-])(?<!\d[,eE])"
            + re.escape(item.value)
            + unit
            + r"(?![\dA-Za-z%‰℃⁰¹²³⁴⁵⁶⁷⁸⁹]|[.,]\d|[ \t]*[/／·*^])"
        )
    elif item.value_type == "date":
        literal = r"(?<!\d)" + re.escape(item.value) + r"(?!\d)"
    elif item.value_type == "boolean":
        literal = r"(?<!\w)(?:" + ("true|是" if item.value == "true" else "false|否") + r")(?!\w)"
    else:
        literal = re.escape(item.value)
    if not any(re.search(literal, q) for q in quotes):
        raise DomainError(ErrorCode.CITATION_INVALID, "事实字面缺少证据")


class FactService:
    """请求级事实服务，唯一确认入口绑定实际决策端。

    字典端核准来源规则和主体可见范围，证据端核实原版定位、授权及字段归属。
    决策端必须逐次核准真实人员、操作、指定来源和全部冲突项。
    """

    def __init__(
        self,
        engine: Engine,
        access: "PgAccess",
        dictionary: DictionaryReader,
        evidence: EvidenceReader,
        approve: Approval,
    ) -> None:
        """只绑定受信身份和 PG 权威库。

        禁止从调用正文读取或替换身份。
        """
        if engine.dialect.name != "postgresql" or not all(
            map(callable, (dictionary, evidence, approve))
        ):
            raise DomainError(ErrorCode.NODE_DISABLED, "事实服务缺少受信端口")
        if not isinstance(access.project_id, UUID):
            raise deny()
        self.engine, self.access = engine, access
        self.project = access.project_id
        self.dictionary, self.evidence, self.approve = dictionary, evidence, approve

    @property
    def params(self) -> dict[str, UUID]:
        """取得服务端授权的租户、项目和审计主体。

        每次产生独立参数以免嵌套调用覆盖外层绑定。
        """
        return dict(
            t=self.access.principal.tenant_id,
            p=self.project,
            actor=self.access.principal.principal_id,
            trace=self.access.trace_id,
        )

    @contextmanager
    def transaction(self, operation: str, target: UUID, action: Action) -> Iterator[Connection]:
        """一并提交主记录、事件和审批引用，拒绝仅在回滚后审计。

        所有第三方异常统一脱敏，禁止泄露原文和受限参数。
        """
        try:
            with self.engine.begin() as conn:
                conn.execute(text("SET LOCAL lock_timeout='3s'"))
                conn.execute(text("SET LOCAL statement_timeout='10s'"))
                self.access.authorize(conn, self.project, action, "1")
                yield conn
                self.access.assert_live(conn)
                self.access.audit(conn, operation, target, allowed=True, reason="ALLOW")
            return
        except DomainError as exc:
            code, retry = exc.code, exc.retryable
        except (SQLAlchemyError, OSError):
            code, retry = ErrorCode.DEPENDENCY_UNAVAILABLE, True
        except (ValueError, KeyError, TypeError):
            code, retry = ErrorCode.RECOVERY_REQUIRED, False
        except Exception:
            code, retry = ErrorCode.DEPENDENCY_UNAVAILABLE, False
        self.access.reject(self.engine, operation, target, code)
        detail = ErrorDetail(type="correlation_id", message=str(self.access.trace_id))
        raise DomainError(code, "事实操作未完成", [detail], retryable=retry) from None

    def verify(self, conn: Connection, item: FactCandidate) -> None:
        """逐一核对当前 I02 字典、来源版本、证据登记和有效性。

        权限锁到提交为止，不能使用候选创建时的旧版审批。
        """
        definition = DictionaryEntry.model_validate(self.dictionary(conn, self.access, item))
        self.access.authorize(conn, item.key.subject_id, Action.READ, "1")
        self.access.authorize(conn, item.key.scope_id, Action.READ, "1")
        self.access.authorize(conn, item.dictionary_id, Action.READ, str(item.dictionary_revision))
        quotes = []
        for e in item.evidence:
            self.access.authorize(conn, e.document_id, Action.READ, str(e.version_id))
            quotes.append(e.quote(self.evidence(conn, self.access, item, e)))
        require_literal(item, tuple(quotes))
        item.require_dictionary(definition, now(conn))

    def _once(
        self,
        conn: Connection,
        key: str,
        request: dict[str, Any],
        decision: UUID | None,
        apply: Callable[[], Receipt],
    ) -> Receipt:
        """同主体的幂等回执只包含标识，绝不重放事实正文。

        同一个决定引用不能再次用于另一个版本或候选。
        """
        if not re.fullmatch(r"[!-~]{1,128}", key):
            raise DomainError(ErrorCode.MODEL_SCHEMA_INVALID, "幂等键无效")
        params = {
            **self.params,
            "key": sha256(key.encode()).hexdigest(),
            "request": digest(request),
            "decision": decision,
        }
        conn.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:lock,0))"),
            {"lock": f"fact:{params['t']}:{params['p']}:{params['actor']}:{params['key']}"},
        )
        old = (
            conn.execute(
                text(f"""
            SELECT request_hash,result FROM fact_command WHERE {_SCOPE}
            AND actor_id=:actor AND key_hash=:key
        """),
                params,
            )
            .mappings()
            .one_or_none()
        )
        if old:
            if old["request_hash"] != params["request"]:
                raise DomainError(ErrorCode.VERSION_CONFLICT, "幂等键已占用")
            return Receipt.model_validate(old["result"])
        result = apply()
        saved = conn.execute(
            text("""
            INSERT INTO fact_command
                (tenant_id,project_id,actor_id,key_hash,request_hash,result,trace_id,decision_id)
            VALUES (:t,:p,:actor,:key,:request,CAST(:result AS jsonb),:trace,:decision)
            ON CONFLICT DO NOTHING RETURNING actor_id
        """),
            {**params, "result": result.model_dump_json()},
        ).scalar_one_or_none()
        if not saved:
            raise DomainError(ErrorCode.VERSION_CONFLICT, "决定已被其他操作使用")
        return result

    def propose(self, data: FactCandidate, key: str) -> Receipt:
        """只登记候选，不推进确认版本。

        每次提取包括幂等重放都核对当前授权范围和证据。
        """
        item = FactCandidate.model_validate(data)
        with self.transaction("fact.propose", item.key.subject_id, Action.WRITE) as conn:
            self.verify(conn, item)
            return self._once(
                conn,
                key,
                {"propose": item.model_dump(mode="json")},
                None,
                lambda: self._insert(conn, item),
            )

    def _insert(self, conn: Connection, item: FactCandidate) -> Receipt:
        """串行登记同语义键的候选，重复来源合并，存在差异就建立冲突边。

        不能按提出时间覆盖已有确认。冲突图保留全部待审值和当前确认版本。
        """
        params: dict[str, Any] = {
            **self.params,
            **item.key.model_dump(),
            "candidate": uuid4(),
            "fact": uuid4(),
            "semantic": digest(item.key.model_dump(mode="json")),
            "fingerprint": item.fingerprint,
        }
        conn.execute(
            text("""
            INSERT INTO fact_record(tenant_id,project_id,fact_id,semantic_key,subject_id,
                subject_type,attribute_key,scope_id,period_start,period_end,trace_id)
            VALUES (:t,:p,:fact,:semantic,:subject_id,:subject_type,:attribute_key,
                :scope_id,:period_start,:period_end,:trace)
            ON CONFLICT(tenant_id,project_id,semantic_key) DO NOTHING
        """),
            params,
        )
        row = (
            conn.execute(
                text(f"""
            SELECT * FROM fact_record WHERE {_SCOPE} AND semantic_key=:semantic FOR UPDATE
        """),
                params,
            )
            .mappings()
            .one()
        )
        params["fact"] = row["fact_id"]
        prior = (
            conn.execute(
                text(f"""
            SELECT candidate_id,status FROM fact_candidate WHERE {_SCOPE}
              AND fact_id=:fact AND fingerprint=:fingerprint
        """),
                params,
            )
            .mappings()
            .one_or_none()
        )
        if prior:
            return Receipt(
                fact_id=row["fact_id"],
                candidate_id=prior["candidate_id"],
                revision=row["revision"],
                generation=row["generation"],
                status=prior["status"],
            )
        peers = (
            conn.execute(
                text(f"""
            SELECT candidate_id,data FROM fact_candidate WHERE {_SCOPE} AND fact_id=:fact
            AND status IN ('confirmed','pending') LIMIT 101
        """),
                params,
            )
            .mappings()
            .all()
        )
        if len(peers) > 100:
            raise DomainError(ErrorCode.PLAN_LIMIT, "同键待审事实过多")
        numeric = item.value_type == "decimal" and item.value is not None
        conn.execute(
            text("""
            INSERT INTO fact_candidate(tenant_id,project_id,fact_id,candidate_id,fingerprint,
                dictionary_id,dictionary_revision,nature,value_type,value_decimal,value_text,unit,
                data,source_time,valid_to,author,trace_id)
            VALUES (:t,:p,:fact,:candidate,:fingerprint,:dictionary_id,:dictionary_revision,:nature,
                :value_type,:number,:literal,:unit,CAST(:data AS jsonb),:source_time,:valid_to,
                :actor,:trace)
        """),
            {
                **params,
                **item.model_dump(),
                "data": item.model_dump_json(),
                "number": Decimal(item.value) if numeric and item.value is not None else None,
                "literal": None if numeric else item.value,
            },
        )
        for e in item.evidence:
            conn.execute(
                text("""
                INSERT INTO fact_evidence(tenant_id,project_id,candidate_id,evidence_id,
                    document_id,version_id,chunk_id,content_hash,quote_start,quote_end)
                VALUES (:t,:p,:candidate,:evidence_id,:document_id,:version_id,
                    :chunk_id,:content_hash,:start,:end)
            """),
                {**params, **e.model_dump()},
            )
        for peer in peers:
            if item.conflicts(FactCandidate.model_validate(peer["data"])):
                conn.execute(
                    text("""
                    INSERT INTO fact_conflict
                        (tenant_id,project_id,fact_id,first_id,second_id,trace_id)
                    VALUES (:t,:p,:fact,:other,:candidate,:trace)
                """),
                    {**params, "other": peer["candidate_id"]},
                )
        conn.execute(
            text(f"""
            UPDATE fact_record SET generation=generation+1,trace_id=:trace
            WHERE {_SCOPE} AND fact_id=:fact
        """),
            params,
        )
        return Receipt(
            fact_id=row["fact_id"],
            candidate_id=params["candidate"],
            revision=row["revision"],
            generation=row["generation"] + 1,
            status="pending",
        )

    def _peers(self, conn: Connection, fact: UUID, candidate: UUID) -> tuple[UUID, ...]:
        """返回与指定候选直接冲突的全部待处理编号。

        其他不相交的冲突由各自的决定处理。
        """
        return tuple(
            conn.execute(
                text(f"""
            SELECT CASE WHEN first_id=:id THEN second_id ELSE first_id END AS other
            FROM fact_conflict WHERE {_SCOPE} AND fact_id=:fact AND resolved_by IS NULL
              AND :id IN (first_id,second_id) ORDER BY other
        """),
                {**self.params, "fact": fact, "id": candidate},
            ).scalars()
        )

    def decide(self, candidate_id: UUID, decision: FactDecision, key: str) -> Receipt:
        """登记受信人工命令，先锁语义键再读取候选，拒绝旧页审批。

        撤销和驳回不要求重取旧原文，但必须核实人员审批权限及具体决定。
        """
        choice = FactDecision.model_validate(decision)
        with self.transaction("fact." + choice.action, candidate_id, Action.APPROVE) as conn:
            params = {**self.params, "candidate": candidate_id}
            rec = (
                conn.execute(
                    text(f"""
                SELECT r.* FROM fact_record r JOIN fact_candidate c {_LINK}
                WHERE r.tenant_id=:t AND r.project_id=:p AND c.candidate_id=:candidate
                FOR UPDATE OF r
            """),
                    params,
                )
                .mappings()
                .one_or_none()
            )
            if not rec:
                raise deny()
            row = (
                conn.execute(
                    text(f"""
                SELECT * FROM fact_candidate WHERE {_SCOPE} AND candidate_id=:candidate
            """),
                    params,
                )
                .mappings()
                .one()
            )
            item = FactCandidate.model_validate(row["data"])
            if (
                item.fingerprint != row["fingerprint"]
                or digest(item.key.model_dump(mode="json")) != rec["semantic_key"]
            ):
                raise DomainError(ErrorCode.RECOVERY_REQUIRED, "候选摘要不一致")
            if (
                self.approve(conn, self.access, rec["fact_id"], candidate_id, item, choice)
                is not True
            ):
                raise DomainError(ErrorCode.APPROVAL_REQUIRED, "缺少当前版本人工决定")
            return self._once(
                conn,
                key,
                {"candidate": str(candidate_id), **choice.model_dump(mode="json")},
                choice.decision_id,
                lambda: self._decide(conn, rec, row, item, choice),
            )

    def _decide(
        self,
        conn: Connection,
        rec: RowMapping,
        row: RowMapping,
        item: FactCandidate,
        choice: FactDecision,
    ) -> Receipt:
        """处理已锁定的决定。确认和撤销追加新版本，驳回只关闭候选。

        选择冲突方时显式关闭对应边，未解决的其他争议仍会阻断下游快照。
        """
        revoke = choice.action == "revoke"
        if choice.expected_generation != rec["generation"] or (
            row["status"] != ("confirmed" if revoke else "pending")
        ):
            raise DomainError(ErrorCode.VERSION_CONFLICT, "事实版本或候选状态已变化")
        fact, candidate = rec["fact_id"], row["candidate_id"]
        peers = self._peers(conn, fact, candidate)
        choice.require_resolution(set(peers))
        revision = rec["revision"]
        status = "revoked" if revoke else "rejected"
        params = {**self.params, "fact": fact, "id": candidate, "decision": choice.decision_id}
        closed = [candidate]
        if choice.action == "confirm":
            self.verify(conn, item)
            status = "confirmed"
            closed.extend(peers)
            # 先结束旧的唯一确认指针，同一键的冲突项必须由人工逐一列出。
            conn.execute(
                text(f"""
                UPDATE fact_candidate SET status='superseded'
                WHERE {_SCOPE} AND fact_id=:fact AND
                  (status='confirmed' OR candidate_id=ANY(CAST(:peers AS uuid[])))
            """),
                {**params, "peers": list(peers)},
            )
        if status != "rejected":
            revision += 1
            conn.execute(
                text("""
                INSERT INTO fact_revision(tenant_id,project_id,fact_id,revision,candidate_id,state,
                    decision_id,confirmed_by,confirmed_at,fingerprint,trace_id)
                VALUES (:t,:p,:fact,:rev,:id,:state,:decision,:actor,clock_timestamp(),:hash,:trace)
            """),
                {**params, "rev": revision, "state": status, "hash": item.fingerprint},
            )
        conn.execute(
            text(f"""
            UPDATE fact_candidate SET status=:state WHERE {_SCOPE} AND candidate_id=:id
        """),
            {**params, "state": status},
        )
        conn.execute(
            text(f"""
            UPDATE fact_conflict SET resolved_by=:decision WHERE {_SCOPE}
              AND fact_id=:fact AND resolved_by IS NULL AND (
                first_id=ANY(CAST(:closed AS uuid[])) OR second_id=ANY(CAST(:closed AS uuid[])))
        """),
            {**params, "closed": closed},
        )
        conn.execute(
            text(f"""
            UPDATE fact_record SET generation=generation+1,revision=:rev,trace_id=:trace
            WHERE {_SCOPE} AND fact_id=:fact
        """),
            {**params, "rev": revision},
        )
        return Receipt.model_validate(
            {
                "fact_id": fact,
                "candidate_id": candidate,
                "revision": revision,
                "generation": rec["generation"] + 1,
                "status": status,
            }
        )

    def current(self, conn: Connection, fact_id: UUID, expected: int) -> FactRevision:
        """只交付手工确认、未撤销、无冲突且所有证据仍可读的指定版本。

        调用方必须在同一 PG 事务内消费，不能用快照代替读取时的授权。
        """
        self.access.authorize(conn, self.project, Action.READ, "1")
        params = {**self.params, "fact": fact_id, "rev": expected}
        head = (
            conn.execute(
                text(f"""
            SELECT * FROM fact_record WHERE {_SCOPE} AND fact_id=:fact FOR SHARE
        """),
                params,
            )
            .mappings()
            .one_or_none()
        )
        if not head:
            raise deny()
        if head["revision"] != expected:
            raise DomainError(ErrorCode.VERSION_CONFLICT, "指定事实版本已变化")
        row = (
            conn.execute(
                text(f"""
            SELECT v.*,c.data FROM fact_revision v JOIN fact_candidate c
            USING(tenant_id,project_id,fact_id,candidate_id)
            WHERE v.tenant_id=:t AND v.project_id=:p AND v.fact_id=:fact AND v.revision=:rev
              AND v.state='confirmed' AND c.status='confirmed'
              AND NOT EXISTS (SELECT 1 FROM fact_conflict WHERE {_SCOPE}
                              AND fact_id=:fact AND resolved_by IS NULL)
        """),
                params,
            )
            .mappings()
            .one_or_none()
        )
        if not row:
            raise DomainError(ErrorCode.REVIEW_BLOCKED, "事实未确认、已撤销或存在冲突")
        item = FactCandidate.model_validate(row["data"])
        if row["fingerprint"] != item.fingerprint or head["semantic_key"] != digest(
            item.key.model_dump(mode="json")
        ):
            raise DomainError(ErrorCode.RECOVERY_REQUIRED, "确认事实摘要不符")
        self.verify(conn, item)
        return FactRevision(
            fact_id=fact_id,
            revision=row["revision"],
            candidate_id=row["candidate_id"],
            data=item,
            confirmed_by=row["confirmed_by"],
            confirmed_at=row["confirmed_at"],
            decision_id=row["decision_id"],
        )

    def candidates(
        self, *, cursor: UUID | None = None, limit: int = 20, conflicts: bool = False
    ) -> tuple[CandidateView, ...]:
        """按项目分页读取待审与当前已确认值，禁止展示未经授权的来源。

        下一页使用最后一项编号。单项失权时整页拒绝交付。
        """
        if type(limit) is not int or not 1 <= limit <= 50:
            raise DomainError(ErrorCode.MODEL_SCHEMA_INVALID, "事实列表分页参数不合法")
        with self.transaction("fact.list", self.project, Action.READ) as conn:
            after = "AND c.candidate_id>:cursor" if cursor else ""
            contested = "AND " + _EXISTS if conflicts else ""
            rows = (
                conn.execute(
                    text(f"""
                SELECT r.generation,c.* FROM fact_record r JOIN fact_candidate c {_LINK}
                WHERE r.tenant_id=:t AND r.project_id=:p AND c.status IN ('pending','confirmed')
                  AND c.valid_to>clock_timestamp() {after} {contested}
                ORDER BY c.candidate_id LIMIT :limit FOR SHARE OF r
            """),
                    {**self.params, "cursor": cursor, "limit": limit},
                )
                .mappings()
                .all()
            )
            result = []
            for row in rows:
                item = FactCandidate.model_validate(row["data"])
                self.verify(conn, item)
                if item.fingerprint != row["fingerprint"]:
                    raise DomainError(ErrorCode.RECOVERY_REQUIRED, "候选来源异常")
                result.append(
                    CandidateView(
                        fact_id=row["fact_id"],
                        candidate_id=row["candidate_id"],
                        generation=row["generation"],
                        status=row["status"],
                        data=item,
                        author=row["author"],
                        competing=self._peers(conn, row["fact_id"], row["candidate_id"]),
                    )
                )
            return tuple(result)
