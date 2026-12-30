package com.industrialai.kb.knowledge.controller;

import com.industrialai.kb.common.model.resp.Envelope;
import com.industrialai.kb.knowledge.enums.KbOperation;
import com.industrialai.kb.knowledge.validation.KbDevelopment;
import jakarta.servlet.http.HttpServletRequest;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PutMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

/** 按库检索设置及版本写入。 */
@RestController
@KbDevelopment
@RequestMapping(KbEndpoint.BASE_PATH)
final class SettingsController {

    private final KbEndpoint endpoint;

    SettingsController(KbEndpoint endpoint) {
        this.endpoint = endpoint;
    }

    @GetMapping("/{kbId}/retrieval-settings")
    ResponseEntity<Envelope> getSettings(@PathVariable String kbId, HttpServletRequest request) {
        return endpoint.execute(KbOperation.GET_SETTINGS, kbId, null, request);
    }

    @PutMapping("/{kbId}/retrieval-settings")
    ResponseEntity<Envelope> saveSettings(@PathVariable String kbId, HttpServletRequest request) {
        return endpoint.execute(KbOperation.SAVE_SETTINGS, kbId, null, request);
    }
}
