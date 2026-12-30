package com.industrialai.kb.common.util;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

import java.io.ByteArrayInputStream;
import java.io.IOException;
import java.io.SequenceInputStream;
import java.nio.charset.CharacterCodingException;
import java.nio.charset.StandardCharsets;
import java.util.Arrays;
import java.util.HexFormat;

import com.fasterxml.jackson.core.JsonProcessingException;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;

class ProtocolJsonBoundaryTest {

    private static final String PREFIX = "{\"text\":\"";
    private static final String TEXT = "界😀";
    private static final byte[] BODY = (PREFIX + TEXT + "\"}").getBytes(StandardCharsets.UTF_8);

    @ParameterizedTest
    @ValueSource(ints = {1, 4})
    void acceptsExactByteLimitAcrossAMultibyteSplit(int splitWithinText) throws IOException {
        try (var input = splitBody(BODY, PREFIX.length() + splitWithinText)) {
            assertThat(ProtocolJson.read(input, BODY.length).path("text").textValue()).isEqualTo(TEXT);
        }
    }

    @ParameterizedTest
    @ValueSource(ints = {1, 4})
    void rejectsOneExtraByteEvenWhenTheCompleteJsonIsValid(int splitWithinText) throws IOException {
        byte[] oversized = Arrays.copyOf(BODY, BODY.length + 1);
        oversized[BODY.length] = ' ';
        try (var input = splitBody(oversized, PREFIX.length() + splitWithinText)) {
            assertThatThrownBy(() -> ProtocolJson.read(input, BODY.length))
                    .isExactlyInstanceOf(IOException.class).hasMessage("JSON 长度超出接收范围");
        }
    }

    @ParameterizedTest
    @ValueSource(strings = {"22e79522", "22c0af22"})
    void rejectsInvalidUtf8InsideAJsonString(String encoded) {
        byte[] bytes = HexFormat.of().parseHex(encoded);
        assertThatThrownBy(() -> ProtocolJson.read(new ByteArrayInputStream(bytes), bytes.length))
                .isInstanceOf(CharacterCodingException.class);
    }

    @Test
    void rejectsASecondJsonValueAfterTheRoot() {
        byte[] bytes = "{} []".getBytes(StandardCharsets.UTF_8);
        assertThatThrownBy(() -> ProtocolJson.read(new ByteArrayInputStream(bytes), bytes.length))
                .isInstanceOf(JsonProcessingException.class);
    }

    private static SequenceInputStream splitBody(byte[] bytes, int split) {
        return new SequenceInputStream(new ByteArrayInputStream(bytes, 0, split),
                new ByteArrayInputStream(bytes, split, bytes.length - split));
    }
}
