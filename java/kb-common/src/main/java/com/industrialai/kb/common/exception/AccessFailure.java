package com.industrialai.kb.common.exception;

/**
 * 标识认证失败或登记不可用。由业务接口决定 HTTP 映射，避免异常携带登记内容。
 */
public final class AccessFailure extends RuntimeException {

    private static final long serialVersionUID = 1L;

    public enum Reason { UNAUTHENTICATED, UNAVAILABLE }

    private final Reason reason;

    public AccessFailure(Reason reason) {
        super(reason.name(), null, false, false);
        this.reason = reason;
    }

    public Reason reason() {
        return reason;
    }
}
