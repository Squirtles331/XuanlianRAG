package com.industrialai.kb;

import static com.industrialai.kb.KbFailure.Code.UPSTREAM_ERROR;

import java.math.BigInteger;
import java.time.Instant;
import java.time.format.DateTimeParseException;
import java.util.ArrayList;
import java.util.List;
import java.util.Set;
import java.util.UUID;
import java.util.function.Function;
import java.util.regex.Pattern;

import com.fasterxml.jackson.databind.JsonNode;

/**
 * 校验 Python 的成功数据并构造冻结契约 DTO。
 *
 * <p>先验证规定字段、来源与上下文标识，再向浏览器投影契约字段。Python 仍负责实际
 * 原文定位和 ACL，Java 拒绝缺证据、错库、错会话及形状不符的响应。
 */
final class UpstreamData {

    // 定位中的绝对路径也可能紧跟左括号、引号或标签分隔符。
    private static final Pattern SYSTEM_PATH = Pattern.compile(
            "(?:^|[\\p{javaWhitespace}\\p{Zs}\\p{Ps}\\p{Pi}\"'=:：,，;；])(?:[A-Za-z]:[\\\\/]|/|\\\\\\\\)");

    private UpstreamData() {
    }

    record Space(UUID kbId, String name, String status, boolean canAsk, boolean canConfigure) {
    }

    record Session(UUID sessionId, UUID kbId, String createdAt) {
    }

    record Settings(UUID kbId, int topK, BigInteger revision) {
    }

    record Message(UUID messageId, UUID sessionId, UUID kbId, String createdAt, String question,
            String answerMode, String resultStatus, int appliedTopK, BigInteger settingsRevision,
            List<Segment> segments) {
    }

    record Segment(String text, Source source) {
    }

    record Source(UUID documentId, BigInteger documentVersion, UUID chunkId, String locator) {
    }

    record Page<T>(List<T> items, String nextCursor) {
    }

    static Object verify(KbOperation operation, BrowserRequest request, JsonNode node) {
        return switch (operation) {
            case LIST_SPACES -> page(node, request.limit(), item -> space(item, null));
            case GET_SPACE -> space(node, request.kbId());
            case LIST_SESSIONS -> page(node, request.limit(), item -> session(item, request.kbId()));
            case CREATE_SESSION -> session(node, request.kbId());
            case LIST_MESSAGES -> page(node, request.limit(), item -> message(item, request));
            case ASK_QUESTION -> askedMessage(node, request);
            case GET_SETTINGS -> settings(node, request.kbId());
            case SAVE_SETTINGS -> savedSettings(node, request);
        };
    }

    private static Space space(JsonNode node, UUID expectedKb) {
        UUID kbId = id(node, "kbId", expectedKb);
        String status = choice(node, "status", Set.of("AVAILABLE", "UNAVAILABLE"));
        boolean canAsk = flag(node, "canAsk");
        boolean canConfigure = flag(node, "canConfigure");
        if (status.equals("UNAVAILABLE") && (canAsk || canConfigure)) {
            throw new KbFailure(UPSTREAM_ERROR);
        }
        return new Space(kbId, text(node, "name", 1, 120), status, canAsk, canConfigure);
    }

    private static Session session(JsonNode node, UUID expectedKb) {
        return new Session(id(node, "sessionId", null), id(node, "kbId", expectedKb), timestamp(node));
    }

    private static Settings settings(JsonNode node, UUID expectedKb) {
        return new Settings(id(node, "kbId", expectedKb), topK(node, "topK"), positive(node, "revision"));
    }

    private static Settings savedSettings(JsonNode node, BrowserRequest request) {
        Settings result = settings(node, request.kbId());
        if (result.topK != request.body().path("topK").intValue()
                || !result.revision.equals(request.body().path("expectedRevision").bigIntegerValue().add(BigInteger.ONE))) {
            throw new KbFailure(UPSTREAM_ERROR);
        }
        return result;
    }

    private static Message message(JsonNode node, BrowserRequest request) {
        UUID messageId = id(node, "messageId", null);
        UUID sessionId = id(node, "sessionId", request.sessionId());
        UUID kbId = id(node, "kbId", request.kbId());
        String status = choice(node, "resultStatus", Set.of("ANSWERED", "NO_RESULTS"));
        String mode = choice(node, "answerMode", Set.of("EXTRACTIVE"));
        int appliedTopK = topK(node, "appliedTopK");
        JsonNode segments = node.path("segments");
        if (!segments.isArray() || segments.size() > appliedTopK
                || status.equals("NO_RESULTS") != segments.isEmpty()) {
            throw new KbFailure(UPSTREAM_ERROR);
        }
        List<Segment> answer = new ArrayList<>(segments.size());
        for (JsonNode segment : segments) {
            JsonNode source = segment.path("source");
            String locator = text(source, "locator", 1, 160);
            if (locator.isBlank() || SYSTEM_PATH.matcher(locator).find()) {
                throw new KbFailure(UPSTREAM_ERROR);
            }
            Source reference = new Source(id(source, "documentId", null), positive(source, "documentVersion"),
                    id(source, "chunkId", null), locator);
            answer.add(new Segment(text(segment, "text", 1, 2000), reference));
        }
        String question = text(node, "question", 1, 2000);
        if (!question.equals(ProtocolJson.trimQuestion(question))) {
            throw new KbFailure(UPSTREAM_ERROR);
        }
        return new Message(messageId, sessionId, kbId, timestamp(node), question, mode, status,
                appliedTopK, positive(node, "settingsRevision"), List.copyOf(answer));
    }

    private static Message askedMessage(JsonNode node, BrowserRequest request) {
        Message result = message(node, request);
        if (!result.question.equals(request.body().path("question").textValue())) {
            throw new KbFailure(UPSTREAM_ERROR);
        }
        return result;
    }

    private static <T> Page<T> page(JsonNode node, int limit, Function<JsonNode, T> verifyItem) {
        JsonNode items = node.path("items");
        JsonNode cursor = node.path("nextCursor");
        if (!items.isArray() || items.size() > limit || !(cursor.isNull() || cursor.isTextual())) {
            throw new KbFailure(UPSTREAM_ERROR);
        }
        List<T> verified = new ArrayList<>(items.size());
        items.forEach(item -> verified.add(verifyItem.apply(item)));
        return new Page<>(List.copyOf(verified), cursor.isNull() ? null : text(node, "nextCursor", 1, 512));
    }

    private static UUID id(JsonNode parent, String field, UUID expected) {
        try {
            UUID id = ProtocolJson.uuid(text(parent, field, 36, 36));
            if (expected != null && !expected.equals(id)) {
                throw new KbFailure(UPSTREAM_ERROR);
            }
            return id;
        } catch (IllegalArgumentException invalid) {
            throw new KbFailure(UPSTREAM_ERROR);
        }
    }

    private static String timestamp(JsonNode node) {
        String value = text(node, "createdAt", 1, 64);
        try {
            if (!value.endsWith("Z")) {
                throw new KbFailure(UPSTREAM_ERROR);
            }
            Instant.parse(value);
            return value;
        } catch (DateTimeParseException invalid) {
            throw new KbFailure(UPSTREAM_ERROR);
        }
    }

    private static String choice(JsonNode node, String field, Set<String> allowed) {
        String value = text(node, field, 1, 64);
        if (!allowed.contains(value)) {
            throw new KbFailure(UPSTREAM_ERROR);
        }
        return value;
    }

    private static String text(JsonNode node, String field, int min, int max) {
        JsonNode value = node.path(field);
        if (!value.isTextual() || !ProtocolJson.textWithin(value.textValue(), min, max)) {
            throw new KbFailure(UPSTREAM_ERROR);
        }
        return value.textValue();
    }

    private static boolean flag(JsonNode node, String field) {
        JsonNode value = node.path(field);
        if (!value.isBoolean()) {
            throw new KbFailure(UPSTREAM_ERROR);
        }
        return value.booleanValue();
    }

    private static int topK(JsonNode node, String field) {
        BigInteger value = positive(node, field);
        if (value.compareTo(BigInteger.valueOf(20)) > 0) {
            throw new KbFailure(UPSTREAM_ERROR);
        }
        return value.intValue();
    }

    private static BigInteger positive(JsonNode node, String field) {
        JsonNode value = node.path(field);
        if (!value.isIntegralNumber() || value.bigIntegerValue().signum() <= 0) {
            throw new KbFailure(UPSTREAM_ERROR);
        }
        return value.bigIntegerValue();
    }
}
