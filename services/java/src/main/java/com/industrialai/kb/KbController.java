package com.industrialai.kb;

import java.util.UUID;

import jakarta.servlet.http.HttpServletRequest;
import jakarta.validation.Validator;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.context.annotation.Profile;
import org.springframework.http.HttpHeaders;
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
@Profile(KbLocalSettings.DEV_PROFILE)
@ConditionalOnProperty(name = KbLocalSettings.DEV_ENABLED, havingValue = "true")
@RequestMapping("/api/v1/kb/knowledge-spaces")
final class KbController {

    private final DevAccess access;
    private final PythonClient client;
    private final Validator validator;
    private final String browserOrigin;

    KbController(DevAccess access, PythonClient client, KbLocalSettings settings, Validator validator) {
        this.access = access;
        this.client = client;
        this.validator = validator;
        browserOrigin = settings.browserOrigin;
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

    record Envelope(String code, String message, Object data, UUID traceId) {
    }
}
