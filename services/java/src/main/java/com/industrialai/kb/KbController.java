package com.industrialai.kb;

import static com.industrialai.kb.KbFailure.Code.INTERNAL_ERROR;

import java.util.UUID;
import java.util.concurrent.TimeUnit;

import jakarta.servlet.http.HttpServletRequest;
import jakarta.validation.Validator;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.context.annotation.Profile;
import org.springframework.core.env.Environment;
import org.springframework.http.CacheControl;
import org.springframework.http.HttpHeaders;
import org.springframework.http.MediaType;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.PutMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

/**
 * 提供本机浏览器使用的八项业务操作。
 *
 * <p>入口统一校验参数、确定可信主体并构造响应。BFF 只转发给 Python，
 * 由 Python 决定权限、状态、证据及写入结果。所有业务响应禁止缓存。
 */
@RestController
@Profile("dev & !prod & !production")
@ConditionalOnProperty(name = "KB_DEV_ENABLED", havingValue = "true")
@RequestMapping("/api/v1/kb/knowledge-spaces")
final class KbController {

    private static final Logger LOGGER = LoggerFactory.getLogger(KbController.class);
    private final DevAccess access;
    private final PythonClient client;
    private final Validator validator;
    private final String browserOrigin;

    KbController(DevAccess access, PythonClient client, Environment env, Validator validator) {
        this.access = access;
        this.client = client;
        this.validator = validator;
        browserOrigin = "http://127.0.0.1:" + KbDevConfiguration.port(env, "KB_BROWSER_PORT", 5173);
    }

    @GetMapping
    ResponseEntity<Envelope> listSpaces(HttpServletRequest request) {
        return execute(KbOperation.LIST_SPACES, null, null, request);
    }

    @GetMapping("/{kbId}")
    ResponseEntity<Envelope> getSpace(@PathVariable String kbId, HttpServletRequest request) {
        return execute(KbOperation.GET_SPACE, kbId, null, request);
    }

    @GetMapping("/{kbId}/sessions")
    ResponseEntity<Envelope> listSessions(@PathVariable String kbId, HttpServletRequest request) {
        return execute(KbOperation.LIST_SESSIONS, kbId, null, request);
    }

    @PostMapping("/{kbId}/sessions")
    ResponseEntity<Envelope> createSession(@PathVariable String kbId, HttpServletRequest request) {
        return execute(KbOperation.CREATE_SESSION, kbId, null, request);
    }

    @GetMapping("/{kbId}/sessions/{sessionId}/messages")
    ResponseEntity<Envelope> listMessages(@PathVariable String kbId, @PathVariable String sessionId,
            HttpServletRequest request) {
        return execute(KbOperation.LIST_MESSAGES, kbId, sessionId, request);
    }

    @PostMapping("/{kbId}/sessions/{sessionId}/messages")
    ResponseEntity<Envelope> askQuestion(@PathVariable String kbId, @PathVariable String sessionId,
            HttpServletRequest request) {
        return execute(KbOperation.ASK_QUESTION, kbId, sessionId, request);
    }

    @GetMapping("/{kbId}/retrieval-settings")
    ResponseEntity<Envelope> getSettings(@PathVariable String kbId, HttpServletRequest request) {
        return execute(KbOperation.GET_SETTINGS, kbId, null, request);
    }

    @PutMapping("/{kbId}/retrieval-settings")
    ResponseEntity<Envelope> saveSettings(@PathVariable String kbId, HttpServletRequest request) {
        return execute(KbOperation.SAVE_SETTINGS, kbId, null, request);
    }

    private ResponseEntity<Envelope> execute(KbOperation operation, String kbId, String sessionId,
            HttpServletRequest request) {
        UUID trace = UUID.randomUUID();
        long started = System.nanoTime();
        try {
            BrowserRequest validated = BrowserRequest.read(operation, kbId, sessionId, request, browserOrigin, validator);
            DevAccess.Identity identity = access.authenticate(BrowserRequest.headers(request, HttpHeaders.AUTHORIZATION));
            Object data = client.execute(operation, validated, identity, trace);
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

    record Envelope(String code, String message, Object data, UUID traceId) {
    }
}
