package com.industrialai.kb;

import static com.industrialai.kb.KbFailure.Code.CAPACITY_LIMIT;
import static com.industrialai.kb.KbFailure.Code.UPSTREAM_ERROR;
import static com.industrialai.kb.KbFailure.Code.UPSTREAM_UNAVAILABLE;

import java.util.UUID;

import com.fasterxml.jackson.databind.JsonNode;
import org.apache.hc.core5.http.ClassicHttpResponse;
import org.apache.hc.core5.http.Header;
import org.apache.hc.core5.http.HttpHeaders;

/**
 * 按当前业务操作校验 Python 的错误并映射到固定错误码。
 *
 * <p>只允许匹配的追踪号及指定错误组合。仅限容量错误携带格式受限的等待提示；
 * 上游正文和动态错误文案不会进入公开响应。
 */
final class KbUpstreamErrors {

    private KbUpstreamErrors() {
    }

    static boolean accepts(KbOperation operation, KbFailure.Code code) {
        boolean write = !operation.method.equals("GET");
        return switch (code) {
            case BAD_REQUEST, FORBIDDEN, UPSTREAM_ERROR, UPSTREAM_UNAVAILABLE, UPSTREAM_TIMEOUT -> true;
            case NOT_FOUND -> operation != KbOperation.LIST_SPACES;
            case PARAM_INVALID -> operation.paged || write;
            case SPACE_UNAVAILABLE, CAPACITY_LIMIT -> write;
            case REVISION_CONFLICT -> operation == KbOperation.SAVE_SETTINGS;
            case IDEMPOTENCY_CONFLICT, REQUEST_IN_PROGRESS -> operation.idempotentKeyRequired;
            case UNAUTHENTICATED, INTERNAL_ERROR -> false;
        };
    }

    static KbFailure translate(KbOperation operation, ClassicHttpResponse response, JsonNode body, UUID trace) {
        JsonNode code = body.path("code");
        JsonNode details = body.path("details");
        if (!code.isTextual() || !body.path("message").isTextual() || !body.path("retryable").isBoolean()
                || !details.isArray() || !details.isEmpty() || !trace.toString().equals(body.path("trace_id").textValue())) {
            return new KbFailure(UPSTREAM_ERROR);
        }
        int status = response.getCode();
        if (status == 503 || (status == 401 && code.textValue().equals("INTERNAL_AUTH_FAILED"))) {
            return new KbFailure(UPSTREAM_UNAVAILABLE);
        }
        KbFailure.Code mapped = KbFailure.Code.fromUpstream(status, code.textValue());
        if (!accepts(operation, mapped)) {
            return new KbFailure(UPSTREAM_ERROR);
        }
        if (mapped == CAPACITY_LIMIT) {
            Header[] after = response.getHeaders(HttpHeaders.RETRY_AFTER);
            if (after.length > 1 || (after.length == 1 && !after[0].getValue().matches("[0-9]{1,10}"))) {
                return new KbFailure(UPSTREAM_ERROR);
            }
            return new KbFailure(mapped, after.length == 1 ? after[0].getValue() : null);
        }
        return new KbFailure(mapped);
    }
}
