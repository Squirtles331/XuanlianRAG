package com.industrialai.kb.knowledge.controller;

import com.industrialai.kb.common.model.resp.Envelope;
import com.industrialai.kb.knowledge.enums.KbOperation;
import com.industrialai.kb.knowledge.validation.KbDevelopment;
import jakarta.servlet.http.HttpServletRequest;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

/** 授权知识库列表和详情。 */
@RestController
@KbDevelopment
@RequestMapping(KbEndpoint.BASE_PATH)
final class SpaceController {

    private final KbEndpoint endpoint;

    SpaceController(KbEndpoint endpoint) {
        this.endpoint = endpoint;
    }

    @GetMapping
    ResponseEntity<Envelope> listSpaces(HttpServletRequest request) {
        return endpoint.execute(KbOperation.LIST_SPACES, null, null, request);
    }

    @GetMapping("/{kbId}")
    ResponseEntity<Envelope> getSpace(@PathVariable String kbId, HttpServletRequest request) {
        return endpoint.execute(KbOperation.GET_SPACE, kbId, null, request);
    }
}
