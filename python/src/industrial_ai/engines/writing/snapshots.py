"""材料与当前授权事实快照的适配。

只接收应用层注入的固定快照读取器。检查不取代模板、任务和对象授权。
"""

from collections.abc import Callable
from uuid import UUID

from sqlalchemy import Connection

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.engines.writing.material import (
    Fact,
    MaterialIR,
    Outline,
    Reference,
    outline_draft,
)
from industrial_ai.engines.writing.store import CheckSources
from industrial_ai.platform.security.contracts import Action
from industrial_ai.platform.security.pg_access import PgAccess

type Projection = dict[str, tuple[str | None, tuple[tuple[UUID, str], ...]]]
type ReadValues = Callable[[Connection, PgAccess, UUID, str, tuple[str, ...]], Projection]


def _keys(outline: Outline) -> tuple[str, ...]:
    """按章节第一次引用的顺序展开所需的事实。

    同一属性即使出现在多个章节也只读取一次。
    """
    return tuple(dict.fromkeys(key for section in outline.sections for key in section.required))


def bound_facts(outline: Outline, values: Projection) -> tuple[Fact, ...]:
    """将固定投影解析为可写入材料的完整事实清单。

    明确的空值表示待补。缺少回读结果可能是权限或服务异常，禁止静默补全。
    """
    keys = _keys(outline)
    if set(keys) != set(values):
        raise DomainError(ErrorCode.VERSION_CONFLICT, "材料与快照属性集合不一致")
    return tuple(
        Fact(
            key=key,
            value=values[key][0],
            evidence=tuple(Reference(ref=ref, digest_hex=h) for ref, h in values[key][1]),
        )
        for key in keys
    )


class SnapshotBinding:
    """将现有来源授权和快照复查绑定到同一请求上下文。

    实例可直接注入材料存储的 check 端口，审核依赖端可用 review 包装。
    """

    def __init__(self, read: ReadValues, check: CheckSources) -> None:
        """保留不可缺省的来源检查和权威快照端口。

        两项都必须由服务端在当前请求内装配。
        """
        self.read, self.check = read, check

    def _facts(self, conn: Connection, access: PgAccess, plan: Outline) -> tuple[Fact, ...]:
        """一次性读取活跃的指定版本。

        不会以新版本替换已失效的模板输入。
        """
        source = plan.snapshot
        values = self.read(conn, access, source.ref, source.digest_hex, _keys(plan))
        return bound_facts(plan, values)

    def draft(
        self, conn: Connection, access: PgAccess, material_id: UUID, outline: Outline
    ) -> MaterialIR:
        """按已批准模板和固定快照生成受授权草稿。

        操作人取自受信身份。草稿须另经材料存储的版本和权限检查后登记。
        """
        plan = Outline.model_validate(outline)
        facts = self._facts(conn, access, plan)
        doc = outline_draft(
            material_id, access.principal.principal_id, plan, {v.key: v for v in facts}.get
        )
        # 来源端口可能等待其他受控对象。草稿离开当前事务前再核对实际
        # 投影，不能仅凭生成前的一次读取沿用已失效的快照。
        if not self(conn, access, doc, Action.WRITE):
            raise DomainError(ErrorCode.EVIDENCE_REVOKED, "材料来源失效")
        return doc

    def __call__(self, conn: Connection, access: PgAccess, doc: MaterialIR, action: Action) -> bool:
        """在每次读取、提交和导出时核对授权与事实字面。

        即使候选重新计算正文摘要，也不能替换证据或改变原始单位。
        """
        return (
            self.check(conn, access, doc, action) is True
            and self._facts(conn, access, doc.outline) == doc.facts
        )

    def review[T](
        self, dependencies: Callable[[Connection, PgAccess, MaterialIR], T]
    ) -> Callable[[Connection, PgAccess, MaterialIR], T]:
        """在原有审核依赖回读前后均核对事实来源。

        既有语义凭证与规则仍由原端口核实，不能从正文推定通过。
        """

        def checked(conn: Connection, access: PgAccess, doc: MaterialIR) -> T:
            """保持审核和快照读取在同一事务中。

            缺失来源直接阻断签核。
            """
            # 不将已经失权的正文传入语义审核端口。检查与回读后再次核对
            # 各自覆盖不同的授权时点，二者不可互相替代。
            if not self(conn, access, doc, Action.READ):
                raise DomainError(ErrorCode.EVIDENCE_REVOKED, "审核材料与事实快照不符")
            result = dependencies(conn, access, doc)
            if not self(conn, access, doc, Action.READ):
                raise DomainError(ErrorCode.EVIDENCE_REVOKED, "审核材料与事实快照不符")
            return result

        return checked
