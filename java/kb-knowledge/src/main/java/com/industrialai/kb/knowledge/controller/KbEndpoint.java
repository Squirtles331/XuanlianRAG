package com.industrialai.kb.knowledge.controller;

import java.util.UUID;

import com.industrialai.kb.common.model.resp.Envelope;
import com.industrialai.kb.knowledge.enums.KbOperation;
import com.industrialai.kb.knowledge.exception.KbFailure;
import com.industrialai.kb.knowledge.model.req.KbRequest;
import com.industrialai.kb.knowledge.service.KbService;
import com.industrialai.kb.knowledge.validation.KbDevelopment;
import com.industrialai.kb.knowledge.validation.KbRequestReader;
import jakarta.servlet.http.HttpServletRequest;
import org.springframework.http.HttpHeaders;
import org.springframework.http.ResponseEntity;
import org.springframework.stereotype.Component;

/** 在 HTTP 边界统一请求校验、错误码、追踪与禁止缓存响应。 */
@Component
@KbDevelopment
final class KbEndpoint {

    static final String BASE_PATH = "/api/v1/kb/knowledge-spaces";

    private final KbService service;
    private final KbRequestReader reader;

    KbEndpoint(KbService service, KbRequestReader reader) {
        this.service = service;
        this.reader = reader;
    }

    ResponseEntity<Envelope> execute(KbOperation operation, String kbId, String sessionId,
            HttpServletRequest request) {
        UUID trace = UUID.randomUUID();
        long started = System.nanoTime();
        try {
            KbRequest validated = reader.read(operation, kbId, sessionId, request);
            Object data = service.execute(operation, validated,
                    KbRequestReader.headers(request, HttpHeaders.AUTHORIZATION), trace);
            KbAccessLog.success(operation, trace, started);
            return KbResponses.success(operation, data, trace);
        } catch (KbFailure failure) {
            KbAccessLog.rejected(operation, failure.code, trace, started);
            return KbResponses.failure(failure, trace);
        } catch (RuntimeException unexpected) {
            KbAccessLog.unexpected(operation, trace, started);
            return KbResponses.unexpected(trace);
        }
    }
}
