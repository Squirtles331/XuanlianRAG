"""开发切片的严格输入与输出模型。

目的：落实冻结的 camelCase 契约；约束：拒绝未知输入和类型强转；边界：无业务副作用。
"""

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StrictInt, field_validator


class DataModel(BaseModel):
    """不可变的契约数据基类。

    目的：避免回执被调用方修改；约束：禁止未知字段；边界：仅承载已校验数据。
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    @field_validator("*")
    @classmethod
    def validate_unicode(cls, value: Any) -> Any:
        """禁止无法编码为 UTF-8 的代理码点。

        目的：避免提交后响应编码失败；约束：不修改合法原文；边界：嵌套字段由各自模型校验。
        """
        if isinstance(value, str):
            value.encode("utf-8")
        return value


class CreateSession(DataModel):
    """创建会话的空对象。

    目的：阻止请求覆盖主体；约束：仅接受空对象；边界：创建由服务编排。
    """


class Question(DataModel):
    """问答输入。

    目的：限制检索工作量；约束：剥离首尾空白后检查；边界：不接收检索参数覆盖。
    """

    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)
    question: str = Field(strict=True, min_length=1, max_length=2000)


class SettingsWrite(DataModel):
    """检索设置比较交换输入。

    目的：防止丢失更新；约束：布尔和浮点不是整数；边界：校验不增加版本。
    """

    topK: StrictInt = Field(ge=1, le=20)
    expectedRevision: StrictInt = Field(ge=1)


class Space(DataModel):
    """可见知识库及计算后的动作标志。

    目的：向界面提供实时状态；约束：无主体字段；边界：可见不代表可写。
    """

    kbId: str
    name: str = Field(min_length=1, max_length=120)
    status: Literal["AVAILABLE", "UNAVAILABLE"]
    canAsk: bool
    canConfigure: bool


class Session(DataModel):
    """会话公开视图。

    目的：标识本人本库会话；约束：归属另存服务端；边界：不包含聊天正文。
    """

    sessionId: str
    kbId: str
    createdAt: str


class Settings(DataModel):
    """个人按库的检索快照。

    目的：回显实际设置；约束：初始版本一；边界：新实例不继承旧运行状态。
    """

    kbId: str
    topK: StrictInt = Field(default=5, ge=1, le=20)
    revision: StrictInt = Field(default=1, ge=1)


class Source(DataModel):
    """原文片段的可验证来源。

    目的：支持逐段回查；约束：无绝对路径；边界：版本失效即不可见。
    """

    documentId: str
    documentVersion: StrictInt = Field(ge=1)
    chunkId: str
    locator: str = Field(min_length=1, max_length=160)


class Segment(DataModel):
    """带唯一来源的真实连续原文。

    目的：抽取式展示；约束：不改写来源文字；边界：不声称模型生成。
    """

    text: str = Field(min_length=1, max_length=2000)
    source: Source


class Message(DataModel):
    """一次完整问答及采用的配置。

    目的：历史和幂等共用不可变记录；约束：服务校验结果来源；边界：零结果无引用。
    """

    messageId: str
    sessionId: str
    kbId: str
    createdAt: str
    question: str
    answerMode: Literal["EXTRACTIVE"] = "EXTRACTIVE"
    resultStatus: Literal["ANSWERED", "NO_RESULTS"]
    appliedTopK: StrictInt = Field(ge=1, le=20)
    settingsRevision: StrictInt = Field(ge=1)
    segments: tuple[Segment, ...]
