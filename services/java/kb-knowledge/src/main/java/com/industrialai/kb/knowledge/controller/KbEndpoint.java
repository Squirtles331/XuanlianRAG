package com.industrialai.kb.knowledge.controller;

import static com.industrialai.kb.knowledge.exception.KbFailure.Code.INTERNAL_ERROR;

import java.util.UUID;
import java.util.concurrent.TimeUnit;

import com.industrialai.kb.common.model.resp.Envelope;
import com.industrialai.kb.knowledge.enums.KbOperation;
import com.industrialai.kb.knowledge.exception.KbFailure;
import com.industrialai.kb.knowledge.model.req.KbRequest;
import com.industrialai.kb.knowledge.service.KbService;
import com.industrialai.kb.knowledge.validation.KbDevelopment;
import com.industrialai.kb.knowledge.validation.KbRequestReader;
import jakarta.servlet.http.HttpServletRequest;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.http.CacheControl;
import org.springframework.http.HttpHeaders;
import org.springframework.http.MediaType;
import org.springframework.http.ResponseEntity;
import org.springframework.stereotype.Component;

/** 在 HTTP 边界统一请求校验、错误码、追踪与禁止缓存响应。 */
@Component
@KbDevelopment
final class KbEndpoint {

    static final String BASE_PATH = "/api/v1/kb/knowledge-spaces";
    private static final Logger LOGGER = LoggerFactory.getLogger(KbEndpoint.class);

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
            recordDecision(operation, "OK", trace, started);
            return response(operation.successStatus).body(new Envelope("OK", "success", data, trace));
        } catch (KbFailure failure) {
            recordDecision(operation, failure.code.name(), trace, started);
            ResponseEntity.BodyBuilder failed = response(failure.code.status);
            if (failure.retryAfter != null) {
                failed.header(HttpHeaders.RETRY_AFTER, failure.retryAfter);
            }
            return failed.body(new Envelope(failure.code.name(), failure.code.message, null, trace));
        } catch (RuntimeException unexpected) {
            LOGGER.error("service=kb-bff operation={} decision={} traceId={} elapsedMs={}",
                    operation, INTERNAL_ERROR, trace, elapsedMillis(started));
            return response(500).body(new Envelope(INTERNAL_ERROR.name(), INTERNAL_ERROR.message, null, trace));
        }
    }

    private static ResponseEntity.BodyBuilder response(int status) {
        return ResponseEntity.status(status).contentType(MediaType.APPLICATION_JSON).cacheControl(CacheControl.noStore());
    }

    private static void recordDecision(KbOperation operation, String code, UUID trace, long started) {
        LOGGER.info("service=kb-bff operation={} decision={} traceId={} elapsedMs={}",
                operation, code, trace, elapsedMillis(started));
    }

    private static long elapsedMillis(long started) {
        return TimeUnit.NANOSECONDS.toMillis(System.nanoTime() - started);
    }
}
