package com.industrialai.kb.knowledge.model.req;

import java.math.BigInteger;

import jakarta.validation.constraints.Max;
import jakarta.validation.constraints.Min;
import jakarta.validation.constraints.Positive;

/** 版本是无损正整数，不能因范围校验收窄成 long。 */
public record SettingsRequest(@Min(1) @Max(20) BigInteger topK, @Positive BigInteger expectedRevision) {
}
