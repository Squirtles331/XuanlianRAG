package com.industrialai.kb.knowledge.model.query;

import java.math.BigInteger;

import com.industrialai.kb.knowledge.exception.KbFailure;
import jakarta.validation.constraints.Max;
import jakarta.validation.constraints.Min;

/** 页大小保留十进制原始精度，校验范围后才能转换为 int。 */
public record PageQuery(@Min(1) @Max(100) BigInteger limit) {

    public static PageQuery parse(String value) {
        if (value == null) {
            return new PageQuery(BigInteger.valueOf(20));
        }
        // 与 Python 的原始查询参数规则一致，拒绝前导零，避免转发时把无效值改写为有效页大小。
        if (!value.matches("[1-9][0-9]{0,2}")) {
            throw new KbFailure(KbFailure.Code.PARAM_INVALID);
        }
        return new PageQuery(new BigInteger(value));
    }
}
