"""私有资产边界及节点启停。

所有资源、处理器和参数为合成夹具。
"""

from uuid import uuid4

import pytest
from tests.unit.test_wp052_assets import revision

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.industry.assets.strategy import StrategyService, check_layers, node_registrations


def test_isolation() -> None:
    """允许自己的策略，不向共享包传播私有策略。

    同名私有策略必须指定当前覆盖来源。
    """
    a = uuid4()
    obj = revision()
    private = obj.model_copy(
        update={
            "asset": obj.asset.model_copy(
                update={"scope_kind": "agent", "scope_id": a, "kind": "I12"}
            )
        }
    )
    check_layers(a, (obj,), (private,))
    with pytest.raises(DomainError):
        check_layers(uuid4(), (obj,), (private,))
    with pytest.raises(DomainError):
        check_layers(a, (private,), ())
    with pytest.raises(DomainError):
        check_layers(
            a,
            (obj.model_copy(update={"asset": obj.asset.model_copy(update={"kind": "I12"})}),),
            (private,),
        )


def test_registration() -> None:
    """只有受审节点才能注册。

    撤权要能阻止现有处理器执行。
    """
    approved = {"M19.skill"}
    nodes = node_registrations(lambda *a: a, lambda k, v: k in approved, dict, dict)
    assert len(nodes) == 1
    assert nodes[0][:4] == ("skill", "1", "M19.skill", "1")
    invoke = nodes[0][-1]
    assert invoke({"test": True}) == {"test": True}
    approved.clear()
    with pytest.raises(DomainError):
        invoke({})


@pytest.mark.parametrize("version", [True, 1.0, 0, 2**63])
def test_strategy_read_requires_exact_positive_version(version):
    """非法修订号不得进入数据库，布尔值与浮点数不能冒充第一版。

    受信服务前的内部类型错误同样要失败关闭。
    """
    service = StrategyService(None, None, None)
    with pytest.raises(DomainError) as exc:
        service.resolve(None, uuid4(), version)
    assert exc.value.code == ErrorCode.MODEL_SCHEMA_INVALID
