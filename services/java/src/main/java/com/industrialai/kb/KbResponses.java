package com.industrialai.kb;

import java.util.UUID;

import org.springframework.http.CacheControl;
import org.springframework.http.HttpHeaders;
import org.springframework.http.MediaType;
import org.springframework.http.ResponseEntity;

/**
 * 组装对外的冻结响应。
 *
 * <p>失败文案只取固定枚举并清空 data。业务响应一律禁止缓存，限流等待提示只用于允许的响应。
 */
final class KbResponses {

    private KbResponses() {
    }

    static ResponseEntity<KbController.Envelope> success(KbOperation operation, Object data, UUID trace) {
        return response(operation.successStatus).body(new KbController.Envelope("OK", "success", data, trace));
    }

    static ResponseEntity<KbController.Envelope> failure(KbFailure failure, UUID trace) {
        var response = response(failure.code.status);
        if (failure.code == KbFailure.Code.CAPACITY_LIMIT && failure.retryAfter != null) {
            response.header(HttpHeaders.RETRY_AFTER, failure.retryAfter);
        }
        return response.body(new KbController.Envelope(failure.code.name(), failure.code.message, null, trace));
    }

    static ResponseEntity<KbController.Envelope> unexpected(UUID trace) {
        return failure(new KbFailure(KbFailure.Code.INTERNAL_ERROR), trace);
    }

    private static ResponseEntity.BodyBuilder response(int status) {
        return ResponseEntity.status(status).contentType(MediaType.APPLICATION_JSON).cacheControl(CacheControl.noStore());
    }
}
