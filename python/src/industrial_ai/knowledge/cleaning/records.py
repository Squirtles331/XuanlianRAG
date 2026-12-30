"""清洗规则的不可变记录类型。

记录只承载单步校验所需的内容，整份血缘由清洗修订复验。
"""

from hashlib import sha256
from typing import Annotated, Literal
from uuid import UUID, uuid5

from pydantic import BaseModel, ConfigDict, Field

from industrial_ai.contracts.document import Digest, Index, Locator

RULE_VERSION: Literal["m13.1"] = "m13.1"
MAX_ISSUES = 60_000
type Code = Annotated[str, Field(pattern=r"^[A-Z][A-Z0-9_]{0,79}$")]


def clean_identifier(parse_id: UUID, parse_digest: str) -> UUID:
    """根据解析修订及规则版本生成稳定的清洗引用。

    不使用时间或执行主体。相同文件在不同租户的解析编号和摘要均不同。
    """
    return uuid5(parse_id, f"{RULE_VERSION}/{parse_digest}")


def digest(value: str) -> str:
    """计算确定性 UTF-8 文本摘要。

    结果只用于内部完整性校验，禁止向其他主体提供相同内容探测接口。
    """
    return sha256(value.encode("utf-8")).hexdigest()


class _Record(BaseModel):
    """不可变的版本化合同。

    输入必须显式声明，避免额外字段把批准状态或身份写入修订。
    """

    model_config = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)


class TransformationLog(_Record):
    """一次字段处理的完整轨迹。

    cell 为原始单元格的顺序号，从一开始。空值代表块本身。仅实际改写时
    留存改写前的字段，方便对照和恢复。日期与单位提示独立于清洗正文。
    """

    rule_version: Literal["m13.1"] = RULE_VERSION
    order: Index
    cell: Index | None
    old_locator: Locator
    new_locator: Locator
    before_hash: Digest
    after_hash: Digest
    original: str | None = Field(repr=False, max_length=1_000_000)
    rules: tuple[Code, ...] = Field(min_length=1, max_length=8)
    hints: tuple[
        tuple[Literal["UNIT", "DATE"], Annotated[str, Field(min_length=1, max_length=32)]], ...
    ] = Field(max_length=16, repr=False)


class SourceMapping(_Record):
    """将相同内容指向更早的来源，保留双方实际块序号和位置。

    仅高置信页边重复从正文视图隐藏。重复表格和其他重复项必须保留结构。
    """

    rule_version: Literal["m13.1"] = RULE_VERSION
    rule: Literal["REPEATED_MARGIN", "DUPLICATE"]
    order: Index
    target: Index
    old_locator: Locator
    new_locator: Locator
    before_hash: Digest
    after_hash: Digest


class QualityIssue(_Record):
    """定位需要复核的质量信号。

    解析器可能只给出包内部件位置，不能据此臆造块序号。
    """

    source: Literal["parser", "cleaner"]
    code: Code
    order: Index | None
    locator: Locator
