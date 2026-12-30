"""用受审提纲和固定快照完成材料登记、中央审核和草稿交付。

版本和命令分别归属材料库、审核库与成果库，不借一次编排产生审批权。
"""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from uuid import UUID, uuid5

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.engines.artifact.delivery import ArtifactManifest, ArtifactRequest, Delivery
from industrial_ai.engines.review.gate import ReviewReport
from industrial_ai.engines.writing.material import (
    Fact,
    MaterialIR,
    Outline,
    Reference,
    Value,
    outline_draft,
)
from industrial_ai.engines.writing.snapshots import SnapshotBinding
from industrial_ai.industry.assets.contracts import digest
from industrial_ai.industry.assets.planning import Materials, Planning, WritingRequest
from industrial_ai.platform.security.contracts import Action


class DraftDelivery(Value):
    """向发起人交回可查询的版本、审核报告和草稿文件号。

    报告可以包含待补、待审核等阻断项，草稿不构成正式交付。
    """

    revision: int
    review: ReviewReport
    artifact: ArtifactManifest


@dataclass(frozen=True, slots=True)
class PlannedDelivery:
    """将规划端的材料协议接到同一身份的快照、材料库、审核及文件服务。

    put 以命令号不可变保存完整请求和材料，重放必须核对两者。matches 回读
    其绑定和当前业务资格。两项均为受控存储端口，禁止从请求体接受确认结果。
    """

    planning: Planning
    delivery: Delivery
    put: Callable[[WritingRequest, MaterialIR, UUID], Reference]
    matches: Callable[[WritingRequest, MaterialIR], bool]

    def __post_init__(self) -> None:
        """拒绝跨项目、跨数据库或遗漏实时快照校验的组合。

        后续单独读取材料、下载草稿仍必须使用同一个快照检查端口。
        """
        catalog = self.planning.catalog
        if catalog.access is not self.delivery.access or catalog.engine is not self.delivery.engine:
            raise DomainError(ErrorCode.ACL_DENIED, "规划与交付上下文不一致")
        if not isinstance(self.delivery.store.check, SnapshotBinding):
            raise DomainError(ErrorCode.DEPENDENCY_UNAVAILABLE, "交付缺少快照复核")

    def produce(self, data: WritingRequest, command: UUID) -> DraftDelivery:
        """提交初版、登记中央审核结论并生成有草稿标识的文件。

        同一命令可在对象保存、版本提交或审核登记后中断并重试。
        重试时核对原始业务依据，不覆盖后来的人工作业。
        """
        data = WritingRequest.model_validate(data)
        service = self.delivery
        store = service.store
        access = service.access
        binding = store.check
        if not isinstance(binding, SnapshotBinding):
            raise DomainError(ErrorCode.DEPENDENCY_UNAVAILABLE, "交付缺少快照复核")
        pinned = Outline.model_validate(self.planning.plan(data))
        # 一次读取全部属性，避免按章节逐项访问数据库。未知属性由快照显式
        # 表示，读取缺项、撤权或摘要不符时不得当作待补值继续出件。
        with service.engine.begin() as conn:
            access.authorize(conn, store.project, Action.WRITE, "1")
            access.authorize(conn, data.material_id, Action.WRITE, "1")
            facts = {v.key: v for v in binding.facts(conn, access, pinned)}

        def outline(value: dict[str, Any]) -> Outline:
            """比对每次实时规划与首次固定的完整章节映射。

            即使仍使用同一个模板号，也不能切换快照、标题或属性。
            """
            if Outline.model_validate(value) != pinned:
                raise DomainError(ErrorCode.VERSION_CONFLICT, "提纲发生变化")
            return pinned

        def persist(request: WritingRequest, doc: MaterialIR, key: UUID) -> Reference:
            """写入候选前后分别核对来源和业务对象绑定。

            对象存储不占用数据库连接。写入结果未知时由原命令重试。
            """
            with service.engine.begin() as conn:
                access.authorize(conn, store.project, Action.WRITE, "1")
                access.authorize(conn, doc.material_id, Action.WRITE, "1")
                if not binding(conn, access, doc, Action.WRITE):
                    raise DomainError(ErrorCode.EVIDENCE_REVOKED, "材料依据已失效")
            try:
                ref = Reference.model_validate(self.put(request, doc, key))
            except OSError:
                raise DomainError(ErrorCode.EFFECT_UNKNOWN, "材料候选待对账") from None
            if ref.digest_hex != doc.digest() or self.matches(request, doc) is not True:
                raise DomainError(ErrorCode.VERSION_CONFLICT, "材料候选与规划不符")
            outline(self.planning.plan(request))
            return ref

        # 同一业务命令的对象、审核与文件分别有稳定标识。初版登记命令还绑定
        # 完整请求，避免换运行号或改导出格式却借同一正文重放旧的登记。
        fingerprint = digest(data.model_dump(mode="json"))
        materials = Materials[Outline, Fact, MaterialIR, Reference, ReviewReport](
            self.planning,
            outline,
            outline_draft,
            lambda _, key: facts[key],
            persist,
            lambda ref, key: store.create(ref, uuid5(key, fingerprint)),
            store.current,
            self.matches,
            service.gate.record,
        )
        revision = materials.prepare(data, uuid5(command, "material"))
        review = materials.submit_review(data, revision, uuid5(command, "review"))
        outline(self.planning.plan(data))
        current = store.current(data.material_id)
        if current.digest() != review.material_hash or self.matches(data, current) is not True:
            raise DomainError(ErrorCode.VERSION_CONFLICT, "送审后材料或规划已变化")
        artifact = service.draft(
            data.material_id,
            ArtifactRequest(revision=revision, format=data.requested_format),
            uuid5(command, "draft"),
        )
        return DraftDelivery(revision=revision, review=review, artifact=artifact)
