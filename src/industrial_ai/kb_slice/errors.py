"""切片独立的安全错误映射。

目的：保持旧平台枚举不变；约束：只有固定提示进入响应；边界：异常原文不外泄。
"""

ERRORS: dict[str, tuple[int, str]] = {
    "BAD_REQUEST": (400, "请求格式错误"),
    "INTERNAL_AUTH_FAILED": (401, "内部认证失败"),
    "FORBIDDEN": (403, "权限不足"),
    "NOT_FOUND": (404, "资源不存在或不可见"),
    "SPACE_UNAVAILABLE": (409, "知识库当前不可用"),
    "REVISION_CONFLICT": (409, "设置已变更，请重新读取"),
    "IDEMPOTENCY_CONFLICT": (409, "幂等键与请求不一致"),
    "REQUEST_IN_PROGRESS": (409, "请求正在处理"),
    "PARAM_INVALID": (422, "参数不符合约定"),
    "CAPACITY_LIMIT": (429, "本轮运行容量已满"),
    "UPSTREAM_UNAVAILABLE": (503, "授权或资料依赖不可用"),
    "UPSTREAM_TIMEOUT": (504, "检索超过时限"),
    "INTERNAL_ERROR": (500, "服务处理失败"),
}


class SliceError(Exception):
    """仅携带允许公开的错误码。

    目的：隔离内部错误细节；约束：只允许冻结码；边界：不得附加凭据或正文。
    """

    def __init__(self, code: str, *, retry_after: int | None = None) -> None:
        if retry_after is not None and (code != "CAPACITY_LIMIT" or retry_after < 1):
            raise ValueError("仅临时容量拥塞允许等待提示")
        self.code = code
        self.retry_after = retry_after
        self.status, self.message = ERRORS[code]
        if retry_after is not None:
            self.message = "请求暂时拥塞，请稍后重试"
        super().__init__(code)
