package com.industrialai.kb.common.util;

import java.io.IOException;
import java.io.InputStream;
import java.nio.ByteBuffer;
import java.nio.charset.CodingErrorAction;
import java.nio.charset.StandardCharsets;
import java.util.UUID;
import java.util.regex.Pattern;

import com.fasterxml.jackson.core.JsonFactory;
import com.fasterxml.jackson.core.StreamReadConstraints;
import com.fasterxml.jackson.core.StreamReadFeature;
import com.fasterxml.jackson.databind.DeserializationFeature;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;

/**
 * 在两跳共用严格 JSON 与标识符解析。
 *
 * <p>拒绝畸形 UTF-8、重复 JSON 字段、尾随内容和缩写 UUID。读取有明确上限，
 * 以便在反序列化之前限制未受信任响应的内存消耗。
 */
public final class ProtocolJson {

    private static final Pattern UUID_FORMAT =
            Pattern.compile("[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}");

    private static final ObjectMapper MAPPER = mapper(16_384);
    private static final ObjectMapper FILE_MAPPER = mapper(512 * 1024);

    private static ObjectMapper mapper(int stringLimit) {
        return new ObjectMapper(JsonFactory.builder()
                .enable(StreamReadFeature.STRICT_DUPLICATE_DETECTION)
                .disable(StreamReadFeature.INCLUDE_SOURCE_IN_LOCATION)
                .streamReadConstraints(StreamReadConstraints.builder().maxNestingDepth(16)
                        .maxStringLength(stringLimit).maxNumberLength(1024).build())
                .build()).enable(DeserializationFeature.FAIL_ON_TRAILING_TOKENS);
    }

    private ProtocolJson() {
    }

    public static JsonNode read(InputStream stream, int limit) throws IOException {
        return read(stream, limit, MAPPER);
    }

    /** 只为含有小文件字节的管理台上传和私有快照放宽单个字符串上限。 */
    public static JsonNode readWithFileContent(InputStream stream, int limit) throws IOException {
        return read(stream, limit, FILE_MAPPER);
    }

    private static JsonNode read(InputStream stream, int limit, ObjectMapper mapper) throws IOException {
        byte[] bytes = stream.readNBytes(limit + 1);
        if (bytes.length == 0 || bytes.length > limit) {
            throw new IOException("JSON 长度超出接收范围");
        }
        String text = StandardCharsets.UTF_8.newDecoder()
                .onMalformedInput(CodingErrorAction.REPORT)
                .onUnmappableCharacter(CodingErrorAction.REPORT)
                .decode(ByteBuffer.wrap(bytes)).toString();
        return mapper.readTree(text);
    }

    public static UUID uuid(String text) {
        if (text == null || !UUID_FORMAT.matcher(text).matches()) {
            throw new IllegalArgumentException("UUID 格式错误");
        }
        return UUID.fromString(text);
    }

    public static String trimQuestion(String value) {
        int start = 0;
        int end = value.length();
        while (start < end && whitespace(value.codePointAt(start))) {
            start += Character.charCount(value.codePointAt(start));
        }
        while (end > start && whitespace(value.codePointBefore(end))) {
            end -= Character.charCount(value.codePointBefore(end));
        }
        return value.substring(start, end);
    }

    private static boolean whitespace(int point) {
        return Character.isWhitespace(point) || Character.isSpaceChar(point) || point == 0x85;
    }

    public static boolean textWithin(String text, int min, int max) {
        int length = text.codePointCount(0, text.length());
        return length >= min && length <= max
                && text.codePoints().noneMatch(point -> point >= 0xD800 && point <= 0xDFFF);
    }
}
