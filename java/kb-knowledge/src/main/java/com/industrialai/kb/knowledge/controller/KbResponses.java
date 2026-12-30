package com.industrialai.kb.knowledge.controller;

import java.util.UUID;

import com.industrialai.kb.common.model.resp.Envelope;
import com.industrialai.kb.knowledge.enums.KbOperation;
import com.industrialai.kb.knowledge.exception.KbFailure;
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

    static ResponseEntity<Envelope> success(KbOperation operation, Object data, UUID trace) {
        return response(operation.successStatus).body(new Envelope("OK", "success", data, trace));
    }

    static ResponseEntity<Envelope> failure(KbFailure failure, UUID trace) {
        var response = response(failure.code.status);
        if (failure.code == KbFailure.Code.CAPACITY_LIMIT && failure.retryAfter != null) {
            response.header(HttpHeaders.RETRY_AFTER, failure.retryAfter);
        }
        return response.body(new Envelope(failure.code.name(), failure.code.message, null, trace));
    }

    static ResponseEntity<Envelope> unexpected(UUID trace) {
        return failure(new KbFailure(KbFailure.Code.INTERNAL_ERROR), trace);
    }

    private static ResponseEntity.BodyBuilder response(int status) {
        return ResponseEntity.status(status).contentType(MediaType.APPLICATION_JSON).cacheControl(CacheControl.noStore());
    }
}
