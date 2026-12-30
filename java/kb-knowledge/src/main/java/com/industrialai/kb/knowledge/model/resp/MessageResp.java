package com.industrialai.kb.knowledge.model.resp;

import java.math.BigInteger;
import java.util.List;
import java.util.UUID;

/**
 * 问答记录与检索快照，每个回答段只携带本段的授权引用。
 */
public record MessageResp(UUID messageId, UUID sessionId, UUID kbId, String createdAt, String question,
        String answerMode, String resultStatus, int appliedTopK, BigInteger settingsRevision, List<Segment> segments) {

    public MessageResp {
        segments = List.copyOf(segments);
    }

    public record Segment(String text, Source source) {
    }

    public record Source(UUID documentId, BigInteger documentVersion, UUID chunkId, String locator) {
    }
}
