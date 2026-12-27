package com.industrialai.kb;

import java.util.UUID;

/**
 * 记录可以转发的固定业务操作。
 *
 * <p>每个目标路径只由操作常量和校验后的 UUID 组成。上游地址及业务路径不能由浏览器指定。
 */
enum KbOperation {
    LIST_SPACES("GET", "", 200, true, false),
    GET_SPACE("GET", "/%s", 200, false, false),
    LIST_SESSIONS("GET", "/%s/sessions", 200, true, false),
    CREATE_SESSION("POST", "/%s/sessions", 201, false, true),
    LIST_MESSAGES("GET", "/%s/sessions/%s/messages", 200, true, false),
    ASK_QUESTION("POST", "/%s/sessions/%s/messages", 201, false, true),
    GET_SETTINGS("GET", "/%s/retrieval-settings", 200, false, false),
    SAVE_SETTINGS("PUT", "/%s/retrieval-settings", 200, false, false);

    final String method;
    final String suffix;
    final int successStatus;
    final boolean paged;
    final boolean idempotentKeyRequired;

    KbOperation(String method, String suffix, int successStatus, boolean paged,
            boolean idempotentKeyRequired) {
        this.method = method;
        this.suffix = suffix;
        this.successStatus = successStatus;
        this.paged = paged;
        this.idempotentKeyRequired = idempotentKeyRequired;
    }

    String upstreamPath(UUID kbId, UUID sessionId) {
        return "/api/v1/dev-kb/knowledge-spaces" + suffix.formatted(kbId, sessionId);
    }

    boolean acceptsUpstreamFailure(KbFailure.Code code) {
        boolean write = !method.equals("GET");
        return switch (code) {
            case BAD_REQUEST, FORBIDDEN, UPSTREAM_ERROR, UPSTREAM_UNAVAILABLE, UPSTREAM_TIMEOUT -> true;
            case NOT_FOUND -> this != LIST_SPACES;
            case PARAM_INVALID -> paged || write;
            case SPACE_UNAVAILABLE, CAPACITY_LIMIT -> write;
            case REVISION_CONFLICT -> this == SAVE_SETTINGS;
            case IDEMPOTENCY_CONFLICT, REQUEST_IN_PROGRESS -> idempotentKeyRequired;
            case UNAUTHENTICATED, INTERNAL_ERROR -> false;
        };
    }
}
