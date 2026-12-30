package com.industrialai.kb.knowledge.model.req;

import java.util.UUID;

import com.fasterxml.jackson.databind.node.ObjectNode;

/** 仅保留允许向上游转发的字段，凭据和原始 Servlet 请求不进入模型。 */
public record KbRequest(UUID kbId, UUID sessionId, String cursor, int limit, UUID key, ObjectNode body) {

    public static final String SUBJECT_HEADER = "X-KB-Expected-Subject";

    @Override
    public String toString() {
        return "KbRequest[redacted]";
    }
}
