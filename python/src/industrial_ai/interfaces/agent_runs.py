"""M06 独立智能体运行的异步提交接口。

调用者只选择固定发布、用途、输入的引用与摘要以及截止时间。身份、项目、
预算和可执行能力均由服务端决定。没有可信依赖时不能绕过 M06 直接创建任务。
"""

import logging
from collections.abc import Callable
from typing import Annotated, Any, ClassVar, Protocol, Self
from uuid import UUID

from fastapi import APIRouter, Request
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, ValidationError, model_validator

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.interfaces.agents import AgentProblem
from industrial_ai.interfaces.http import (
    DEFAULT_MESSAGES,
    Credential,
    IdempotencyKey,
    ProtectedRoute,
)
from industrial_ai.interfaces.tasks import RetryReceipt
from industrial_ai.runtime.task_engine.contracts import CreateTask


class Body(BaseModel):
    """提交智能体运行需要的五个参数。

    智能体标识只能来自路径，不允许客户端上传输入原文、身份、会话或预算信息。
    """

    model_config = ConfigDict(
        extra="forbid",
        frozen=True,
        hide_input_in_errors=True,
        json_schema_extra={
            "examples": [
                {
                    "release_id": "00000000-0000-4000-8000-000000000001",
                    "purpose": "qa",
                    "input_ref": "00000000-0000-4000-8000-000000000002",
                    "input_digest": "a" * 64,
                    "deadline": "2030-01-01T00:00:00Z",
                }
            ]
        },
    )

    # 直接沿用 M09 的字段元数据及验证器，尤其是用途空白、摘要格式和时间精度。
    # 在 HTTP 解析阶段保留原始时间格式检查，避免先宽松转换再错误地接受时间戳。
    release_id: UUID = Field(description="已发布的固定版本，禁止客户端覆盖为别名")
    purpose: Annotated[str, CreateTask.model_fields["purpose"]]
    input_ref: UUID = Field(description="已经登记且可授权的输入引用")
    input_digest: Annotated[str, CreateTask.model_fields["input_digest"]]
    deadline: Annotated[AwareDatetime, CreateTask.model_fields["deadline"]]

    def task(self, agent_id: UUID) -> CreateTask:
        """合并路径标识和已验证字段，生成 M09 的创建命令。

        如果任务合同后来增加跨字段约束，仍应对请求返回脱敏字段错误。
        """
        try:
            return CreateTask.model_validate({"agent_id": agent_id, **self.model_dump()})
        except ValidationError:
            raise DomainError(ErrorCode.MODEL_SCHEMA_INVALID, "运行参数无效") from None


class Submitter(Protocol):
    """由组合根注入的 M06 运行提交端口。

    任务、发布、输入和预算由装配好的服务核验，接口层不选择执行器。
    """

    def submit(self, data: CreateTask, key: str) -> dict[str, Any]:
        """按当前请求的权限和幂等键受理一次独立运行。

        返回已持久化的任务与运行标识，拒绝时不得生成模拟回执。
        """
        ...


class RunReceipt(RetryReceipt):
    """异步运行的受理回执。

    使用与 M09 重试相同的任务、运行标识和相对地址。受理不代表执行完成。
    """

    model_config = ConfigDict(title="RunReceipt", hide_input_in_errors=True)

    @model_validator(mode="after")
    def validate_urls(self) -> Self:
        """只允许 M09 返回的本次运行相对地址。

        接收方会携带授权头访问这两个地址，禁止传出外部链接、其他运行或查询凭据。
        """
        path = f"/api/v1/runs/{self.run_id}"
        if self.status_url != path or self.events_url != path + "/events":
            raise ValueError("运行回执地址无效")
        return self


class _RunRoute(ProtectedRoute):
    """沿用智能体接口鉴权与脱敏结构。

    使用运行提交专用错误文案，不向客户端返回内部适配器故障详情。
    """

    logger = logging.getLogger(__name__)
    label = "agent"
    problem_type = AgentProblem
    messages: ClassVar[dict[int, str]] = {
        **DEFAULT_MESSAGES,
        422: "运行参数无效",
        503: "智能体运行服务暂不可用",
    }


def agent_run_router(factory: Callable[[str, UUID], Submitter]) -> APIRouter:
    """注册独立运行的唯一创建入口。

    所有请求使用通用身份头与幂等头校验。只将通过合同检查的命令提交给受信服务。
    """
    router = APIRouter(
        prefix="/api/v1/agents",
        tags=["agents"],
        route_class=_RunRoute,
        responses=_RunRoute.error_responses(),
    )

    @router.post("/{agent_id}/runs", status_code=202, response_model=RunReceipt)
    def submit_run(
        request: Request,
        auth: Credential,
        agent_id: UUID,
        data: Body,
        key: IdempotencyKey,
    ) -> dict[str, Any]:
        """提交一次使用固定发布版本的独立智能体运行。

        同一请求重试使用相同幂等键。受理后通过 status_url 查询进度，
        或通过 events_url 订阅授权事件。请求不能自行指定执行器或预算授权。
        """
        command = data.task(agent_id)
        return factory(auth.credentials, request.state.http_trace).submit(command, key)

    return router
