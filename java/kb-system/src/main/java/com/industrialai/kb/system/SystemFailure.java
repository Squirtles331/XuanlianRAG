package com.industrialai.kb.system;

/** 只携带固定的错误说明。输入、文件路径和异常链均不写入响应或日志。 */
final class SystemFailure extends RuntimeException {

    private static final long serialVersionUID = 1L;
    final int status;
    final String code;

    SystemFailure(int status, String code, String message) {
        super(message, null, false, false);
        this.status = status;
        this.code = code;
    }

    static SystemFailure invalid(String message) {
        return new SystemFailure(422, "PARAM_INVALID", message);
    }

    static SystemFailure conflict(String message) {
        return new SystemFailure(409, "CONFLICT", message);
    }

    static SystemFailure denied() {
        return new SystemFailure(403, "FORBIDDEN", "当前账号没有此项管理权限");
    }

    static SystemFailure missing() {
        return new SystemFailure(404, "NOT_FOUND", "管理对象不存在");
    }
}
