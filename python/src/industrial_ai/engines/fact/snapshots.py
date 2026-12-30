"""事实快照的固定、再次授权、指标运算和证据失效处理。

正式成果必须通过当前事务读取快照，不能仅凭旧摘要发布。
"""

import re
from collections.abc import Callable
from hashlib import sha256
from typing import TYPE_CHECKING, Self
from uuid import UUID, uuid4

from pydantic import Field, model_validator
from sqlalchemy import Connection, text

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.engines.fact.contracts import Data, Digest, FactCandidate, Positive, digest
from industrial_ai.engines.fact.metrics import (
    FactSnapshot,
    Formula,
    Metric,
    calculate,
    snapshot_digest,
)
from industrial_ai.engines.fact.service import FactService, deny
from industrial_ai.platform.security.contracts import Action

if TYPE_CHECKING:
    from industrial_ai.platform.security.pg_access import PgAccess


class Selection(Data):
    """使用者看过的确切事实版本。

    不支持指向浮动的最新版本。
    """

    fact_id: UUID
    revision: Positive


class Freeze(Data):
    """带审批标识的快照固定请求。

    同一事实不能出现两次。按稳定编号加锁，避免两名操作者以相反顺序锁定。
    """

    items: tuple[Selection, ...] = Field(min_length=1, max_length=256)
    decision_id: UUID

    @model_validator(mode="after")
    def unique(self) -> Self:
        """禁止同一事实重复计入快照。

        保留请求顺序以便核对原始幂等指纹。
        """
        if len({i.fact_id for i in self.items}) != len(self.items):
            raise ValueError("重复事实")
        return self


class Frozen(Data):
    """返回已经签核的快照身份。

    后续材料和指标必须再次检查可用状态。
    """

    snapshot_id: UUID
    digest: Digest


class SnapshotItem(Selection):
    """用于追溯某次快照内已确认的事实和证据。

    隐去内部决定号和审核人员身份。
    """

    data: FactCandidate


class SnapshotView(Frozen):
    """当前仍获授权的固定事实集合。

    快照编号与摘要可与材料提纲中的同一引用核对。
    """

    facts: tuple[SnapshotItem, ...]


type VerifyDecision = Callable[[Connection, "PgAccess", UUID, str], bool]
type ReadFormula = Callable[[Connection, "PgAccess", UUID, int], Formula]
type CheckRevocation = Callable[[Connection, "PgAccess", UUID, UUID], bool]

_FILTER = "tenant_id=:t AND project_id=:p AND snapshot_id=:id"


def project_material(
    snapshot: FactSnapshot, expected: str, attributes: tuple[str, ...]
) -> dict[str, tuple[str | None, tuple[tuple[UUID, str], ...]]]:
    """提取模板指定的已确认字面和原始证据编号、摘要。

    纯投影不授予读取权限，业务读取须经 material_values 在当前事务核权。
    缺失、未知、估算都不产生确定断言，估算依据仍可追溯到原快照。
    """
    snapshot = FactSnapshot.model_validate(snapshot)
    if snapshot.digest != expected or snapshot_digest(snapshot.facts) != expected:
        raise DomainError(ErrorCode.VERSION_CONFLICT, "材料引用的快照摘要不一致")
    if len(attributes) > 1024 or len(set(attributes)) != len(attributes):
        raise DomainError(ErrorCode.MODEL_SCHEMA_INVALID, "材料事实键数量或唯一性不符")
    result: dict[str, tuple[str | None, tuple[tuple[UUID, str], ...]]] = {
        key: (None, ()) for key in attributes
    }
    seen: set[str] = set()
    for revision in snapshot.facts:
        data = revision.data
        key = data.key.attribute_key
        if key not in result:
            continue
        # 提纲仅携带属性键。涉及多个主体或统计期间时不能按遍历顺序
        # 猜测业务口径，必须先重新选取无歧义的固定快照。
        if key in seen:
            raise DomainError(ErrorCode.VERSION_CONFLICT, "材料属性存在多个事实口径")
        seen.add(key)
        value = None if data.nature in ("unknown", "estimate") else data.value
        if value is not None and data.unit is not None:
            value = f"{value} {data.unit}"
        result[key] = (value, tuple((e.evidence_id, e.content_hash) for e in data.evidence))
    return result


class SnapshotService:
    """当前主体授权的快照与计算服务。

    签核检查和批准的 I03 公式通过只读端口提供，不允许外部调用或提交事务。
    """

    def __init__(self, facts: FactService, decision: VerifyDecision, formula: ReadFormula) -> None:
        """指定真实签核核对及公式画像读取端。

        端口缺失时禁止固定正式快照。
        """
        if not callable(decision) or not callable(formula):
            raise DomainError(ErrorCode.NODE_DISABLED, "缺少快照授权端口")
        self.facts = facts
        self.decision = decision
        self.formula = formula

    def freeze(self, data: Freeze, key: str) -> Frozen:
        """确认原版、冲突、当前权限和专家签核后，原子登记不可变快照。

        对相同命令的重放同样检查当前状态。失效的旧快照不得补签或重建。
        """
        spec = Freeze.model_validate(data)
        if not re.fullmatch(r"[!-~]{1,128}", key):
            raise DomainError(ErrorCode.MODEL_SCHEMA_INVALID, "快照幂等键无效")
        svc = self.facts
        params = {
            **svc.params,
            "key": sha256(key.encode()).hexdigest(),
            "req": digest(spec.model_dump(mode="json")),
            "decision": spec.decision_id,
        }
        with svc.transaction("fact.snapshot", spec.decision_id, Action.APPROVE) as conn:
            conn.execute(
                text("SELECT pg_advisory_xact_lock(hashtextextended(:lock,0))"),
                {"lock": f"snapshot:{params['t']}:{params['p']}:{params['actor']}:{params['key']}"},
            )
            prior = (
                conn.execute(
                    text("""
                SELECT snapshot_id,request_hash FROM fact_snapshot
                WHERE tenant_id=:t AND project_id=:p AND actor_id=:actor AND key_hash=:key
            """),
                    params,
                )
                .mappings()
                .one_or_none()
            )
            if prior:
                if prior["request_hash"] != params["req"]:
                    raise DomainError(ErrorCode.VERSION_CONFLICT, "快照请求不一致")
                snapshot = self.read(conn, prior["snapshot_id"])
                return Frozen(snapshot_id=snapshot.snapshot_id, digest=snapshot.digest)
            items = tuple(
                svc.current(conn, i.fact_id, i.revision)
                for i in sorted(spec.items, key=lambda i: i.fact_id)
            )
            value = snapshot_digest(items)
            if self.decision(conn, svc.access, spec.decision_id, value) is not True:
                raise DomainError(ErrorCode.APPROVAL_REQUIRED, "缺少快照签核")
            ref = uuid4()
            saved = conn.execute(
                text("""
                INSERT INTO fact_snapshot(tenant_id,project_id,snapshot_id,actor_id,
                    decision_id,digest,request_hash,key_hash,trace_id)
                VALUES (:t,:p,:id,:actor,:decision,:digest,:req,:key,:trace)
                ON CONFLICT DO NOTHING RETURNING snapshot_id
            """),
                {**params, "id": ref, "digest": value},
            ).scalar_one_or_none()
            if not saved:
                raise DomainError(ErrorCode.VERSION_CONFLICT, "快照签核已用于另一请求")
            conn.execute(
                text("""
                INSERT INTO snapshot_item(tenant_id,project_id,snapshot_id,fact_id,revision)
                VALUES (:t,:p,:id,:fact,:rev)
            """),
                [{**svc.params, "id": ref, "fact": i.fact_id, "rev": i.revision} for i in items],
            )
            return Frozen(snapshot_id=ref, digest=value)

    def read(self, conn: Connection, snapshot_id: UUID) -> FactSnapshot:
        """依赖读取必须和正式交付共用连接及事务，等待期间再次发生撤销也会阻断。

        先按统一顺序锁事实再锁快照，与主记录变化触发器保持相同锁顺序。
        """
        svc = self.facts
        svc.access.authorize(conn, svc.project, Action.READ, "1")
        params = {**svc.params, "id": snapshot_id}
        refs = (
            conn.execute(
                text(f"""
            SELECT fact_id,revision FROM snapshot_item WHERE {_FILTER} ORDER BY fact_id
        """),
                params,
            )
            .mappings()
            .all()
        )
        if not refs:
            raise deny()
        items = tuple(svc.current(conn, row["fact_id"], row["revision"]) for row in refs)
        row = (
            conn.execute(
                text(f"""
            SELECT digest,decision_id,invalidated_at FROM fact_snapshot
            WHERE {_FILTER} FOR SHARE
        """),
                params,
            )
            .mappings()
            .one()
        )
        digest_now = snapshot_digest(items)
        if (
            row["invalidated_at"] is not None
            or row["digest"] != digest_now
            or (self.decision(conn, svc.access, row["decision_id"], digest_now) is not True)
        ):
            raise DomainError(ErrorCode.REVIEW_BLOCKED, "快照需要重新审核")
        return FactSnapshot(snapshot_id=snapshot_id, digest=digest_now, facts=items)

    def inspect(self, snapshot_id: UUID) -> SnapshotView:
        """返回已重新核验的事实与证据，不传递审批凭据。

        原文失权或已有撤销记录时整份快照不可见。
        """
        with self.facts.transaction("fact.snapshot.read", snapshot_id, Action.READ) as conn:
            snapshot = self.read(conn, snapshot_id)
            return SnapshotView(
                snapshot_id=snapshot.snapshot_id,
                digest=snapshot.digest,
                facts=tuple(
                    SnapshotItem(fact_id=item.fact_id, revision=item.revision, data=item.data)
                    for item in snapshot.facts
                ),
            )

    def metric(self, snapshot_id: UUID, formula_id: UUID, revision: int) -> Metric:
        """从经批准的公式版本计算，不采纳模型输出的计算结果。

        同一事务中重查快照和公式，不直接从接口接受运算符。
        """
        svc = self.facts
        with svc.transaction("fact.metric", snapshot_id, Action.READ) as conn:
            definition = Formula.model_validate(
                self.formula(conn, svc.access, formula_id, revision)
            )
            if (definition.formula_id, definition.revision) != (formula_id, revision):
                raise DomainError(ErrorCode.VERSION_CONFLICT, "公式版本不一致")
            # 公式端口读取期间，签核或依据可能已撤销。最后一步回读快照，
            # 只对当前仍有效的已确认版本执行纯计算。
            snapshot = self.read(conn, snapshot_id)
            return calculate(snapshot, definition)

    def material_values(
        self,
        conn: Connection,
        access: "PgAccess",
        snapshot_id: UUID,
        expected: str,
        attributes: tuple[str, ...],
    ) -> dict[str, tuple[str | None, tuple[tuple[UUID, str], ...]]]:
        """按调用材料服务的同一身份、连接及事务回读固定快照。

        不允许借用其他主体的事实服务，也不另开事务导致权限检查与登记分离。
        """
        if (
            access is not self.facts.access
            or conn.engine is not self.facts.engine
            or not conn.in_transaction()
        ):
            raise deny()
        return project_material(self.read(conn, snapshot_id), expected, attributes)

    def invalidate(self, document_id: UUID, version_id: UUID, verify: CheckRevocation) -> int:
        """已核实的资料撤销或换版事件按证据索引标记全部下游快照。

        重复投递只处理仍有效的快照。事件尚未到达时读取路径也核对实时原版，
        防止在失效传播窗口内继续出具成果。
        """
        svc = self.facts
        with svc.transaction("fact.invalidate", document_id, Action.WRITE) as conn:
            if verify(conn, svc.access, document_id, version_id) is not True:
                raise deny()
            result = conn.execute(
                text("""
                UPDATE fact_snapshot s SET invalidated_at=clock_timestamp(),invalidation='evidence'
                WHERE s.tenant_id=:t AND s.project_id=:p AND s.invalidated_at IS NULL
                  AND EXISTS (
                    SELECT 1 FROM snapshot_item i JOIN fact_revision v
                      USING(tenant_id,project_id,fact_id,revision)
                    JOIN fact_evidence e USING(tenant_id,project_id,candidate_id)
                    WHERE i.tenant_id=s.tenant_id AND i.project_id=s.project_id
                      AND i.snapshot_id=s.snapshot_id
                      AND e.document_id=:doc AND e.version_id=:version
                )
            """),
                {**svc.params, "doc": document_id, "version": version_id},
            )
            return result.rowcount
