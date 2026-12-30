"""资料分析、诊断、规划和材料编写的受信异步入口。

发布、输入、配额和幂等由 M06/M09 核对，客户端不提供方法、评分或审核结果。
"""

from collections.abc import Callable
from uuid import UUID

from fastapi import APIRouter, Request

from industrial_ai.interfaces.agent_runs import RunReceipt, Submitter, _RunRoute
from industrial_ai.interfaces.http import Credential, IdempotencyKey
from industrial_ai.runtime.agent_runtime.workbench import Workbench
from industrial_ai.runtime.task_engine.contracts import CreateTask


def industrial_run_router(
    factory: Callable[[str, UUID], tuple[Workbench, Submitter]],
    *,
    scenes: frozenset[str] | None = None,
) -> APIRouter:
    """请求级工厂提供同一授权主体下的工作台和 M06 受理端。

    各场景固定，调用者不能替换业务处理器。
    """
    router = APIRouter(
        prefix="/api/v1",
        tags=["industrial-runs"],
        route_class=_RunRoute,
        responses=_RunRoute.error_responses(),
    )

    def analyze(
        request: Request, auth: Credential, data: CreateTask, key: IdempotencyKey
    ) -> RunReceipt:
        """按配置提交受权资料分析。

        解析结果、证据与事实候选由各自权威服务保存。
        """
        work, runtime = factory(auth.credentials, request.state.http_trace)
        work.require_scene("analysis", data)
        return RunReceipt.model_validate(runtime.submit(data, key))

    def diagnose(
        request: Request, auth: Credential, data: CreateTask, key: IdempotencyKey
    ) -> RunReceipt:
        """提交受审问卷的候选诊断运行。

        受理不能代替业务授权或人工确认。
        """
        work, runtime = factory(auth.credentials, request.state.http_trace)
        work.require_scene("diagnosis", data)
        return RunReceipt.model_validate(runtime.submit(data, key))

    def plan(
        request: Request, auth: Credential, data: CreateTask, key: IdempotencyKey
    ) -> RunReceipt:
        """提交建设路线及材料计划运行。

        不创建审核结论或直接发布材料。
        """
        work, runtime = factory(auth.credentials, request.state.http_trace)
        work.require_scene("planning", data)
        return RunReceipt.model_validate(runtime.submit(data, key))

    def write_material(
        request: Request, auth: Credential, data: CreateTask, key: IdempotencyKey
    ) -> RunReceipt:
        """受理绑定到材料编写发布的候选生成任务。

        模板、事实和材料版本只由受支持的输入引用解析。此入口不写入正文，
        不接受审批结论，也不能把候选补丁升级为正式成果。
        """
        work, runtime = factory(auth.credentials, request.state.http_trace)
        work.require_scene("writing", data)
        return RunReceipt.model_validate(runtime.submit(data, key))

    # 基础装配只注册实际配置的场景。路由是否出现不代替请求时的发布与权限检查，
    # 客户端不能借另一场景提交同一智能体或复用旧任务。
    for scene, path, endpoint in (
        ("analysis", "/analyses/runs", analyze),
        ("diagnosis", "/diagnoses/runs", diagnose),
        ("planning", "/plans/runs", plan),
        ("writing", "/materials/runs", write_material),
    ):
        if scenes is None or scene in scenes:
            router.add_api_route(path, endpoint, methods=["POST"], status_code=202)
    return router
