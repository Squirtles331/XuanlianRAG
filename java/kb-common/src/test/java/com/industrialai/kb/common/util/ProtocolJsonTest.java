package com.industrialai.kb.common.util;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

import java.io.ByteArrayInputStream;
import java.io.IOException;
import java.nio.charset.StandardCharsets;

import org.junit.jupiter.api.Test;

/** 浏览器和上游共用同一套严格解析约束。 */
class ProtocolJsonTest {

    @Test
    void rejectsMalformedTrailingDuplicateAndOversizedInput() {
        for (byte[] bytes : new byte[][] {
                new byte[] {'"', (byte) 0xc3, '"'},
                "{} {}".getBytes(StandardCharsets.UTF_8),
                "{\"k\":1,\"k\":2}".getBytes(StandardCharsets.UTF_8),
                new byte[33]}) {
            assertThatThrownBy(() -> ProtocolJson.read(new ByteArrayInputStream(bytes), 32))
                    .isInstanceOf(IOException.class);
        }
    }

    @Test
    void countsUnicodeCodePointsAndRejectsAbbreviatedIdentifiers() {
        String single = ProtocolJson.trimQuestion("\u0085\u3000🚀\u00a0");
        assertThat(ProtocolJson.textWithin(single, 1, 1)).isTrue();
        assertThat(ProtocolJson.textWithin("\ud800", 1, 1)).isFalse();
        assertThatThrownBy(() -> ProtocolJson.uuid("1-1-1-1-1")).isInstanceOf(IllegalArgumentException.class);
    }
}
