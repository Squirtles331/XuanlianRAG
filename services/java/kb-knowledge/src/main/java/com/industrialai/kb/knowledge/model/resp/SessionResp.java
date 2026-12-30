package com.industrialai.kb.knowledge.model.resp;

import java.util.UUID;

/**
 * 本人会话的公开字段，时间保留经校验的原始 UTC 表示。
 */
public record SessionResp(UUID sessionId, UUID kbId, String createdAt) {
}
