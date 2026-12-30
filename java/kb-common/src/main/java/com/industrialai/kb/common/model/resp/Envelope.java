package com.industrialai.kb.common.model.resp;

import java.util.UUID;

/** 浏览器响应仅包含冻结契约的四个字段，失败时 data 始终为空。 */
public record Envelope(String code, String message, Object data, UUID traceId) {
}
