"""工作台纠错至经验候选的跨包事务。

仅在测试库写入合成反馈，不代替真实脱敏、评测或人工签核。
"""

from uuid import uuid4

import pytest

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.industry.assets.experience import Experiences, Ports, workbench_source
from industrial_ai.industry.assets.service import AssetCatalog, AssetPorts
from industrial_ai.runtime.agent_runtime.workbench import Feedback, Workbench
from tests.integration.test_wp019_registry import fx as fx
from tests.unit.test_wp066_experience import proposal

pytestmark = pytest.mark.integration


@pytest.mark.parametrize(
    "changed", ["author_id", "result_id", "correction_ref", "expected_revision", "revoked"]
)
def test_feedback_identity_and_late_revocation(fx, changed):
    """M06 的反馈作者、回答及版本必须精确传递到 I10 候选。

    脱敏回调错绑或撤权不得占用成功幂等键。恢复后可重试，后续撤权阻止回读。
    """
    catalog = AssetCatalog(
        fx.engine,
        fx.access,
        AssetPorts(fx.m04, lambda *_: False, lambda *_: False, lambda *_: False),
    )
    seed = proposal().source
    feedback = Feedback(
        run_id=seed.run_id,
        result_id=seed.result_id,
        expected_revision=seed.expected_revision,
        rating=1,
        category=seed.category,
        correction_ref=seed.correction_ref,
    )
    valid = [True]
    work = Workbench(
        fx.access,
        catalog.transaction,
        (),
        lambda *_: {},
        lambda *_: (),
        lambda *_: False,
        lambda c, a, f: valid[0] and f == feedback,
        lambda *_: {},
    )
    identifier = work.feedback(feedback, "correction").feedback_id
    request = seed.request.model_copy(update={"feedback_id": identifier})
    source = seed.model_copy(
        update={
            "request": request,
            "tenant_id": fx.tenant,
            "project_id": fx.project,
            "author_id": fx.actor,
        }
    )
    fault = [True]

    def enrich(conn, request, action):
        """只提供合成的受权脱敏和共享许可。

        首次模拟读取错误或权限收回，再恢复原始依据。
        """
        if not fault[0]:
            return source
        if changed == "revoked":
            valid[0] = False
            return source
        return source.model_copy(update={changed: 8 if changed == "expected_revision" else uuid4()})

    def forbidden(*args):
        """候选登记不得调用后续审批、评测或采纳。

        意外到达这些端口直接使测试失败。
        """
        pytest.fail("未授权采纳")

    service = Experiences(
        fx.access,
        Ports(
            catalog.transaction,
            workbench_source(work.correction, enrich),
            forbidden,
            forbidden,
            forbidden,
        ),
    )
    with pytest.raises(DomainError) as exc:
        service.apply(None, request, "once")
    assert exc.value.code == (
        ErrorCode.ACL_DENIED if changed == "revoked" else ErrorCode.EVIDENCE_REVOKED
    )
    fault[0], valid[0] = False, True
    receipt = service.apply(None, request, "once")
    assert receipt == service.get(receipt.candidate_id) == service.apply(None, request, "once")
    valid[0] = False
    with pytest.raises(DomainError) as exc:
        service.get(receipt.candidate_id)
    assert exc.value.code == ErrorCode.ACL_DENIED
