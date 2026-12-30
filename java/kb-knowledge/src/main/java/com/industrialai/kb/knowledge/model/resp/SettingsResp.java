package com.industrialai.kb.knowledge.model.resp;

import java.math.BigInteger;
import java.util.UUID;

/**
 * 当前主体在指定库的检索设置，版本以任意精度正整数传输。
 */
public record SettingsResp(UUID kbId, int topK, BigInteger revision) {
}
