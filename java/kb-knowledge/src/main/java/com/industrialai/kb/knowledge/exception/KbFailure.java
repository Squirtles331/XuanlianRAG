package com.industrialai.kb.knowledge.exception;

import java.util.Arrays;

/**
 * 定义冻结契约允许向浏览器返回的失败。
 *
 * <p>错误消息来自固定枚举，调用链的异常和上游正文始终留在服务边界内。
 * <p>只有临时容量不足允许附带 Retry-After。
 */
public final class KbFailure extends RuntimeException {

    private static final long serialVersionUID = 1L;

    public enum Code {
        BAD_REQUEST(400, "请求格式无效，请修正"),
        UNAUTHENTICATED(401, "请重新认证"),
        FORBIDDEN(403, "权限不足"),
        NOT_FOUND(404, "资源不可用，请返回授权列表"),
        SPACE_UNAVAILABLE(409, "知识库已不可用，请刷新库状态"),
        REVISION_CONFLICT(409, "设置已变更，请重新读取"),
        IDEMPOTENCY_CONFLICT(409, "相同幂等键已用于其他请求"),
        REQUEST_IN_PROGRESS(409, "请求处理中，请稍后核实"),
        PARAM_INVALID(422, "参数无效，请修正"),
        CAPACITY_LIMIT(429, "当前容量已满，请稍后处理"),
        INTERNAL_ERROR(500, "请求失败，请提供追踪编号"),
        UPSTREAM_ERROR(502, "上游响应异常，请提供追踪编号"),
        UPSTREAM_UNAVAILABLE(503, "本机上游服务或授权暂不可用"),
        UPSTREAM_TIMEOUT(504, "上游处理超时，结果未确认");

        public final int status;
        public final String message;

        Code(int status, String message) {
            this.status = status;
            this.message = message;
        }

        public static Code fromUpstream(int status, String name) {
            return Arrays.stream(values())
                    .filter(code -> code != UNAUTHENTICATED && code != INTERNAL_ERROR
                            && code.status == status && code.name().equals(name))
                    .findFirst()
                    .orElse(UPSTREAM_ERROR);
        }
    }

    public final Code code;
    public final String retryAfter;

    public KbFailure(Code code) {
        this(code, null);
    }

    public KbFailure(Code code, String retryAfter) {
        super(code.name(), null, false, false);
        this.code = code;
        this.retryAfter = retryAfter;
    }
}
