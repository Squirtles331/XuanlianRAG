"""问答、纠错和材料联办的基础版组合合同。

不使用默认授权或模型，仅验证服务装配的依赖与接口声明。
"""

import pytest
from tests.contract.test_compat_app import settings, unavailable

from industrial_ai.bootstrap.app import create_app
from industrial_ai.bootstrap.industrial import IndustrialPorts

pytestmark = pytest.mark.contract


@pytest.mark.parametrize(
    "options",
    [
        {"planned_delivery": unavailable},
        {"experience": unavailable},
        {"review_correction": unavailable, "answer_policy": unavailable},
        {"answer_policy": unavailable, "feedback_target": unavailable},
        {"snapshots": unavailable},
    ],
)
def test_missing_business_dependencies_are_not_installed(options):
    """缺失交付、反馈或事实前置时拒绝部分装配。

    反馈来源核验必须唯一，不能在失败后切换到更宽的端口。
    """
    with pytest.raises(ValueError):
        IndustrialPorts.basic(**options)


def test_declared_business_routes_and_question_history():
    """验证组合后的问答、业务、反馈和草稿入口可被同一客户端发现。

    不触发任何端口，不提前注册生产发布能力。
    """
    ports = IndustrialPorts.basic(
        answer_policy=unavailable,
        experience=unavailable,
        facts=unavailable,
        snapshots=unavailable,
        delivery=unavailable,
        planned_delivery=unavailable,
    )
    schema = create_app(settings(), agent_access=unavailable, industrial=ports).openapi()
    paths = schema["paths"]
    for key in ("sessions", "experience-candidates", "feedback", "materials/from-plan"):
        route = paths["/api/v1/" + key]["post"]
        assert any(p["name"] == "Idempotency-Key" and p["required"] for p in route["parameters"])
        assert route["security"]
    assert {"get", "post"} <= paths["/api/v1/sessions"].keys()
    assert {"run_id", "result_id", "expected_revision"} <= set(
        schema["components"]["schemas"]["QuestionTurn"]["required"]
    )
    assert "/api/v1/workflows/{workflow_id}/releases" not in paths
    assert (
        "/api/v1/feedback"
        not in create_app(
            settings(), agent_access=unavailable, industrial=IndustrialPorts.basic()
        ).openapi()["paths"]
    )
