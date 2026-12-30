package com.industrialai.kb.knowledge.model.resp;

import java.util.UUID;

/**
 * 已授权知识库及当前主体可用的操作。
 */
public record SpaceResp(UUID kbId, String name, String status, boolean canAsk, boolean canConfigure) {
}
