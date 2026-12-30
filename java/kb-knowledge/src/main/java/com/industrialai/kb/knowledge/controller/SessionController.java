package com.industrialai.kb.knowledge.controller;

import com.industrialai.kb.common.model.resp.Envelope;
import com.industrialai.kb.knowledge.enums.KbOperation;
import com.industrialai.kb.knowledge.validation.KbDevelopment;
import jakarta.servlet.http.HttpServletRequest;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

/** 本人会话与问答消息。 */
@RestController
@KbDevelopment
@RequestMapping(KbEndpoint.BASE_PATH)
final class SessionController {

    private final KbEndpoint endpoint;

    SessionController(KbEndpoint endpoint) {
        this.endpoint = endpoint;
    }

    @GetMapping("/{kbId}/sessions")
    ResponseEntity<Envelope> listSessions(@PathVariable String kbId, HttpServletRequest request) {
        return endpoint.execute(KbOperation.LIST_SESSIONS, kbId, null, request);
    }

    @PostMapping("/{kbId}/sessions")
    ResponseEntity<Envelope> createSession(@PathVariable String kbId, HttpServletRequest request) {
        return endpoint.execute(KbOperation.CREATE_SESSION, kbId, null, request);
    }

    @GetMapping("/{kbId}/sessions/{sessionId}/messages")
    ResponseEntity<Envelope> listMessages(@PathVariable String kbId, @PathVariable String sessionId,
            HttpServletRequest request) {
        return endpoint.execute(KbOperation.LIST_MESSAGES, kbId, sessionId, request);
    }

    @PostMapping("/{kbId}/sessions/{sessionId}/messages")
    ResponseEntity<Envelope> askQuestion(@PathVariable String kbId, @PathVariable String sessionId,
            HttpServletRequest request) {
        return endpoint.execute(KbOperation.ASK_QUESTION, kbId, sessionId, request);
    }
}
