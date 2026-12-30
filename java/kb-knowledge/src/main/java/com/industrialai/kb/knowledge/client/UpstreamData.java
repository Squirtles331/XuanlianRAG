package com.industrialai.kb.knowledge.client;

import static com.industrialai.kb.knowledge.exception.KbFailure.Code.UPSTREAM_ERROR;

import java.math.BigInteger;
import java.time.Instant;
import java.time.format.DateTimeParseException;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.HashSet;
import java.util.List;
import java.util.Set;
import java.util.UUID;
import java.util.function.Function;
import java.util.regex.Pattern;

import com.fasterxml.jackson.databind.JsonNode;
import com.industrialai.kb.common.util.ProtocolJson;
import com.industrialai.kb.knowledge.enums.KbOperation;
import com.industrialai.kb.knowledge.exception.KbFailure;
import com.industrialai.kb.knowledge.model.req.KbRequest;
import com.industrialai.kb.knowledge.model.resp.MessageResp;
import com.industrialai.kb.knowledge.model.resp.MessageResp.Segment;
import com.industrialai.kb.knowledge.model.resp.MessageResp.Source;
import com.industrialai.kb.knowledge.model.resp.PageResp;
import com.industrialai.kb.knowledge.model.resp.SessionResp;
import com.industrialai.kb.knowledge.model.resp.SettingsResp;
import com.industrialai.kb.knowledge.model.resp.SpaceResp;

/**
 * 校验 Python 的成功数据并构造冻结契约 DTO。
 *
 * <p>先验证规定字段、来源与上下文标识，再向浏览器投影契约字段。Python 仍负责实际
 * 原文定位和 ACL，Java 拒绝缺证据、错库、错会话及形状不符的响应。
 */
final class UpstreamData {

    // Python 按规范小写 UUID 文本排序。UUID.compareTo 会按有符号长整数比较，最高位为 1 时顺序不同。
    private static final Comparator<UUID> ID_ORDER = Comparator.comparing(UUID::toString);

    // 定位中的绝对路径也可能紧跟左括号、引号或标签分隔符。
    private static final Pattern SYSTEM_PATH = Pattern.compile(
            "(?:^|[\\p{javaWhitespace}\\p{Zs}\\p{Ps}\\p{Pi}\"'=:：,，;；])(?:[A-Za-z]:[\\\\/]|/|\\\\\\\\)");

    private UpstreamData() {
    }

    static Object verify(KbOperation operation, KbRequest request, JsonNode node) {
        return switch (operation) {
            case LIST_SPACES -> page(node, request.limit(), item -> space(item, null), SpaceResp::kbId,
                    Comparator.comparing(SpaceResp::kbId, ID_ORDER));
            case GET_SPACE -> space(node, request.kbId());
            case LIST_SESSIONS -> historyPage(node, request.limit(), item -> session(item, request.kbId()),
                    SessionResp::sessionId, SessionResp::createdAt);
            case CREATE_SESSION -> session(node, request.kbId());
            case LIST_MESSAGES -> historyPage(node, request.limit(), item -> message(item, request),
                    MessageResp::messageId, MessageResp::createdAt);
            case ASK_QUESTION -> askedMessage(node, request);
            case GET_SETTINGS -> settings(node, request.kbId());
            case SAVE_SETTINGS -> savedSettings(node, request);
        };
    }

    private static SpaceResp space(JsonNode node, UUID expectedKb) {
        UUID kbId = id(node, "kbId", expectedKb);
        String status = choice(node, "status", Set.of("AVAILABLE", "UNAVAILABLE"));
        boolean canAsk = flag(node, "canAsk");
        boolean canConfigure = flag(node, "canConfigure");
        if (status.equals("UNAVAILABLE") && (canAsk || canConfigure)) {
            throw new KbFailure(UPSTREAM_ERROR);
        }
        return new SpaceResp(kbId, text(node, "name", 1, 120), status, canAsk, canConfigure);
    }

    private static SessionResp session(JsonNode node, UUID expectedKb) {
        return new SessionResp(id(node, "sessionId", null), id(node, "kbId", expectedKb), timestamp(node));
    }

    private static SettingsResp settings(JsonNode node, UUID expectedKb) {
        return new SettingsResp(id(node, "kbId", expectedKb), topK(node, "topK"), positive(node, "revision"));
    }

    private static SettingsResp savedSettings(JsonNode node, KbRequest request) {
        SettingsResp result = settings(node, request.kbId());
        BigInteger expectedRevision = request.body().path("expectedRevision").bigIntegerValue();
        if (result.topK() != request.body().path("topK").intValue()
                || !result.revision().equals(expectedRevision.add(BigInteger.ONE))) {
            throw new KbFailure(UPSTREAM_ERROR);
        }
        return result;
    }

    private static MessageResp message(JsonNode node, KbRequest request) {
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
        return new MessageResp(messageId, sessionId, kbId, timestamp(node), question, mode, status,
                appliedTopK, positive(node, "settingsRevision"), answer);
    }

    private static MessageResp askedMessage(JsonNode node, KbRequest request) {
        MessageResp result = message(node, request);
        if (!result.question().equals(request.body().path("question").textValue())) {
            throw new KbFailure(UPSTREAM_ERROR);
        }
        return result;
    }

    private static <T> PageResp<T> historyPage(JsonNode node, int limit, Function<JsonNode, T> verifyItem,
            Function<T, UUID> itemId, Function<T, String> createdAt) {
        // 用实际时刻比较不同小数精度的 UTC 文本，同刻再按资源标识倒序。保留原始时间文本供前端展示。
        Comparator<T> newestFirst = Comparator.comparing(createdAt.andThen(Instant::parse))
                .thenComparing(itemId, ID_ORDER).reversed();
        return page(node, limit, verifyItem, itemId, newestFirst);
    }

    private static <T> PageResp<T> page(JsonNode node, int limit, Function<JsonNode, T> verifyItem,
            Function<T, UUID> itemId, Comparator<T> order) {
        JsonNode items = node.path("items");
        JsonNode cursor = node.path("nextCursor");
        if (!items.isArray() || items.size() > limit || !(cursor.isNull() || cursor.isTextual())) {
            throw new KbFailure(UPSTREAM_ERROR);
        }
        List<T> verified = new ArrayList<>(items.size());
        // 游标绑定上游排序末键，本地重排或剔除重复项会掩盖分页错误。只校验当页，失败时拒绝整页。
        Set<UUID> seen = new HashSet<>();
        for (JsonNode item : items) {
            T current = verifyItem.apply(item);
            if (!seen.add(itemId.apply(current))
                    || (!verified.isEmpty() && order.compare(verified.get(verified.size() - 1), current) >= 0)) {
                throw new KbFailure(UPSTREAM_ERROR);
            }
            verified.add(current);
        }
        return new PageResp<>(verified, cursor.isNull() ? null : text(node, "nextCursor", 1, 512));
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
