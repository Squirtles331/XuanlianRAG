"""逐请求读取本机私有委派登记。

目的：独立验证内部身份；约束：先核对主体再做业务；边界：重载失败不使用旧授权。
"""

import hmac
import json
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from pydantic import AwareDatetime, Field, SecretStr, StrictBool, StrictInt, ValidationError

from industrial_ai.kb_slice.errors import SliceError
from industrial_ai.kb_slice.models import DataModel
from industrial_ai.kb_slice.private_registry import read_private_registry

UUID_PATTERN = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\Z")
AUDIENCE = "kb-python"
PURPOSE = "kb-local-development"


def unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    """拒绝重复 JSON 字段。

    目的：避免两个解析器选择不同值；约束：适用于嵌套对象；边界：错误不包含字段值。
    """
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate field")
        result[key] = value
    return result


class Grant(DataModel):
    """单库动作和来源授权。

    目的：强制最小范围；约束：无通配来源；边界：空来源不能返回原文。
    """

    kbId: str = Field(pattern=UUID_PATTERN)
    actions: frozenset[Literal["view", "ask", "configure"]]
    sourceIds: frozenset[str]


class Credential(DataModel):
    """限时开发委派。

    目的：绑定主体与开发空间；约束：凭据不参与表示；边界：不是企业身份或审批。
    """

    token: SecretStr
    subject: str = Field(pattern=UUID_PATTERN)
    developmentSpace: str = Field(pattern=UUID_PATTERN)
    audience: str
    purpose: str
    enabled: StrictBool
    validFrom: AwareDatetime
    expiresAt: AwareDatetime
    grants: tuple[Grant, ...] = Field(max_length=64)

    def owner(self) -> tuple[str, str]:
        """取得服务端可信分区键。

        目的：隔离不同运行空间；约束：不取请求字段；边界：仅服务内部使用。
        """
        return self.developmentSpace, self.subject


class SpaceState(DataModel):
    """知识库实时状态。

    目的：允许操作者撤回可用状态；约束：只有冻结枚举；边界：不承载原文。
    """

    kbId: str = Field(pattern=UUID_PATTERN)
    status: Literal["AVAILABLE", "UNAVAILABLE"]


class Registry(DataModel):
    """完整私有授权快照。

    目的：一次读取获得一致配置；约束：容量有限；边界：无上一次配置回退。
    """

    version: StrictInt = Field(ge=1, le=1)
    credentials: tuple[Credential, ...] = Field(min_length=1, max_length=64)
    spaces: tuple[SpaceState, ...] = Field(max_length=64)


def load_registry(path: Path) -> Registry:
    """原子读取并验证受限本机登记。

    目的：支持及时撤权；约束：最多一兆字节且无重复登记；边界：任何读取失败关闭授权。
    """
    try:
        raw = read_private_registry(path)
        if len(raw) > 1_048_576:
            raise ValueError("oversized registry")
        data = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=unique_object)
        registry = Registry.model_validate(data)
        tokens = [c.token.get_secret_value() for c in registry.credentials]
        owners = [c.owner() for c in registry.credentials]
        spaces = [s.kbId for s in registry.spaces]
        if len(set(tokens)) != len(tokens) or len(set(owners)) != len(owners):
            raise ValueError("duplicate credential")
        if len(set(spaces)) != len(spaces):
            raise ValueError("duplicate space")
        for credential in registry.credentials:
            token = credential.token.get_secret_value()
            if not 32 <= len(token) <= 512 or not re.fullmatch(r"[A-Za-z0-9._~-]+", token):
                raise ValueError("invalid credential format")
            if credential.expiresAt <= credential.validFrom:
                raise ValueError("invalid interval")
            ids = [g.kbId for g in credential.grants]
            if len(set(ids)) != len(ids) or not set(ids).issubset(spaces):
                raise ValueError("invalid grant")
            if any(not UUID_PATTERN.fullmatch(s) for g in credential.grants for s in g.sourceIds):
                raise ValueError("invalid source")
        return registry
    except (OSError, ValueError, RecursionError, ValidationError) as exc:
        raise SliceError("UPSTREAM_UNAVAILABLE") from exc


def authenticate(
    path: Path, authorization: tuple[str, ...], expected: tuple[str, ...]
) -> tuple[Registry, Credential]:
    """独立认证委派并先核对预期主体。

    目的：封闭两跳错配；约束：拒绝重复头及规范化放行；边界：尚未访问业务或回执。
    """
    if len(authorization) != 1 or not authorization[0].startswith("Bearer "):
        raise SliceError("INTERNAL_AUTH_FAILED")
    supplied = authorization[0][7:]
    if not re.fullmatch(r"[A-Za-z0-9._~-]{32,512}", supplied):
        raise SliceError("INTERNAL_AUTH_FAILED")
    registry = load_registry(path)
    credential = next(
        (
            c
            for c in registry.credentials
            if hmac.compare_digest(c.token.get_secret_value(), supplied)
        ),
        None,
    )
    now = datetime.now(UTC)
    if (
        credential is None
        or not credential.enabled
        or credential.audience != AUDIENCE
        or credential.purpose != PURPOSE
        or not credential.validFrom <= now < credential.expiresAt
        or len(expected) != 1
        or not UUID_PATTERN.fullmatch(expected[0])
        or expected[0] != credential.subject
    ):
        raise SliceError("INTERNAL_AUTH_FAILED")
    return registry, credential
