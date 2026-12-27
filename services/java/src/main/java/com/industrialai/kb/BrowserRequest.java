package com.industrialai.kb;

import static com.industrialai.kb.KbFailure.Code.BAD_REQUEST;
import static com.industrialai.kb.KbFailure.Code.FORBIDDEN;
import static com.industrialai.kb.KbFailure.Code.PARAM_INVALID;

import java.io.IOException;
import java.math.BigInteger;
import java.net.URLDecoder;
import java.nio.ByteBuffer;
import java.nio.charset.CodingErrorAction;
import java.nio.charset.StandardCharsets;
import java.util.Collections;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.UUID;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.validation.Validator;
import jakarta.validation.constraints.Max;
import jakarta.validation.constraints.Min;
import jakarta.validation.constraints.Positive;
import org.springframework.http.MediaType;

/**
 * 校验浏览器请求并提取允许被转发的参数。
 *
 * <p>对入站来源、头、查询和 JSON 使用独立约束。输出只携带冻结契约允许的字段，
 * 未知字段和浏览器伪造的内部身份不会到达 Python。
 */
record BrowserRequest(UUID kbId, UUID sessionId, String cursor, int limit, UUID key, ObjectNode body) {

    static final String SUBJECT_HEADER = "X-KB-Expected-Subject";
    private static final Set<String> FORBIDDEN_HEADERS = Set.of(
            SUBJECT_HEADER, "X-User", "X-User-Id", "X-Tenant", "X-Tenant-Id",
            "X-Role", "X-Roles", "X-Forwarded-User", "X-Remote-User", "X-Proxy-User");

    static BrowserRequest read(KbOperation operation, String kb, String session,
            HttpServletRequest raw, String browserOrigin, Validator validator) {
        rejectIdentityHeaders(raw);
        if (!operation.method.equals(raw.getMethod())) {
            throw new KbFailure(BAD_REQUEST);
        }
        Map<String, String> query = query(raw.getQueryString(), operation.paged);
        checkOrigin(raw, browserOrigin);
        UUID kbId = kb == null ? null : uuid(kb);
        UUID sessionId = session == null ? null : uuid(session);
        UUID key = operation.idempotentKeyRequired
                ? uuid(singleHeader(raw, "Idempotency-Key")) : null;
        ObjectNode body = operation.method.equals("GET") ? noBody(raw) : body(operation, raw, validator);
        String cursor = query.get("cursor");
        if (cursor != null && !ProtocolJson.textWithin(cursor, 1, 512)) {
            throw new KbFailure(BAD_REQUEST);
        }
        return new BrowserRequest(kbId, sessionId, cursor, limit(query.get("limit")), key, body);
    }

    static List<String> headers(HttpServletRequest request, String name) {
        return Collections.list(request.getHeaders(name));
    }

    private static void rejectIdentityHeaders(HttpServletRequest raw) {
        for (String name : Collections.list(raw.getHeaderNames())) {
            if (FORBIDDEN_HEADERS.stream().anyMatch(name::equalsIgnoreCase)) {
                throw new KbFailure(BAD_REQUEST);
            }
        }
    }

    private static void checkOrigin(HttpServletRequest request, String browserOrigin) {
        List<String> hosts = headers(request, "Host");
        List<String> origins = headers(request, "Origin");
        String frontendHost = browserOrigin.substring("http://".length());
        if (hosts.size() != 1 || (!hosts.get(0).equals(frontendHost)
                && !hosts.get(0).equals("127.0.0.1:" + request.getLocalPort()))
                || origins.size() > 1 || (origins.size() == 1 && !origins.get(0).equals(browserOrigin))
                || headers(request, "Sec-Fetch-Site").stream().anyMatch("cross-site"::equalsIgnoreCase)) {
            throw new KbFailure(FORBIDDEN);
        }
    }

    private static Map<String, String> query(String encoded, boolean paged) {
        Map<String, String> values = new HashMap<>();
        if (encoded == null || encoded.isEmpty()) {
            return values;
        }
        for (String pair : encoded.split("&", -1)) {
            int equals = pair.indexOf('=');
            String name = decode(equals < 0 ? pair : pair.substring(0, equals));
            String value = equals < 0 ? "" : decode(pair.substring(equals + 1));
            if (!paged || !(name.equals("cursor") || name.equals("limit"))
                    || values.putIfAbsent(name, value) != null) {
                throw new KbFailure(BAD_REQUEST);
            }
        }
        return values;
    }

    private static String decode(String raw) {
        if (raw.chars().anyMatch(ch -> ch > 127)) {
            throw new KbFailure(BAD_REQUEST);
        }
        try {
            String encoded = URLDecoder.decode(raw, StandardCharsets.ISO_8859_1);
            return StandardCharsets.UTF_8.newDecoder()
                    .onMalformedInput(CodingErrorAction.REPORT)
                    .decode(ByteBuffer.wrap(encoded.getBytes(StandardCharsets.ISO_8859_1))).toString();
        } catch (IllegalArgumentException | IOException invalid) {
            throw new KbFailure(BAD_REQUEST);
        }
    }

    private static int limit(String value) {
        if (value == null) {
            return 20;
        }
        if (!value.matches("[0-9]+")) {
            throw new KbFailure(PARAM_INVALID);
        }
        BigInteger number = new BigInteger(value);
        if (number.signum() <= 0 || number.compareTo(BigInteger.valueOf(100)) > 0) {
            throw new KbFailure(PARAM_INVALID);
        }
        return number.intValue();
    }

    private static String singleHeader(HttpServletRequest request, String name) {
        List<String> values = headers(request, name);
        if (values.size() != 1) {
            throw new KbFailure(BAD_REQUEST);
        }
        return values.get(0);
    }

    private static UUID uuid(String text) {
        try {
            return ProtocolJson.uuid(text);
        } catch (IllegalArgumentException invalid) {
            throw new KbFailure(BAD_REQUEST);
        }
    }

    private static ObjectNode noBody(HttpServletRequest request) {
        if (request.getContentLengthLong() > 0 || request.getHeader("Transfer-Encoding") != null) {
            throw new KbFailure(BAD_REQUEST);
        }
        return null;
    }

    private static ObjectNode body(KbOperation operation, HttpServletRequest raw, Validator validator) {
        JsonNode input;
        try {
            MediaType contentType = MediaType.parseMediaType(singleHeader(raw, "Content-Type"));
            if (!MediaType.APPLICATION_JSON.equalsTypeAndSubtype(contentType)
                    || (contentType.getCharset() != null && !StandardCharsets.UTF_8.equals(contentType.getCharset()))) {
                throw new KbFailure(BAD_REQUEST);
            }
            input = ProtocolJson.read(raw.getInputStream(), 65_536);
        } catch (IllegalArgumentException | IOException invalidBody) {
            throw new KbFailure(BAD_REQUEST);
        }
        if (containsSubjectField(input)) {
            throw new KbFailure(BAD_REQUEST);
        }
        if (!input.isObject()) {
            throw new KbFailure(PARAM_INVALID);
        }
        Set<String> allowed = switch (operation) {
            case CREATE_SESSION -> Set.of();
            case ASK_QUESTION -> Set.of("question");
            case SAVE_SETTINGS -> Set.of("topK", "expectedRevision");
            default -> throw new KbFailure(BAD_REQUEST);
        };
        var fieldNames = input.fieldNames();
        while (fieldNames.hasNext()) {
            if (!allowed.contains(fieldNames.next())) {
                throw new KbFailure(BAD_REQUEST);
            }
        }
        ObjectNode safe = ProtocolJson.MAPPER.createObjectNode();
        if (operation == KbOperation.ASK_QUESTION) {
            JsonNode question = input.path("question");
            if (!question.isTextual()) {
                throw new KbFailure(PARAM_INVALID);
            }
            String normalized = ProtocolJson.trimQuestion(question.textValue());
            if (!ProtocolJson.textWithin(normalized, 1, 2000)) {
                throw new KbFailure(PARAM_INVALID);
            }
            safe.put("question", normalized);
        } else if (operation == KbOperation.SAVE_SETTINGS) {
            JsonNode topK = input.path("topK");
            JsonNode revision = input.path("expectedRevision");
            if (!topK.isIntegralNumber() || !topK.canConvertToInt() || !revision.isIntegralNumber()) {
                throw new KbFailure(PARAM_INVALID);
            }
            var settings = new SettingsUpdate(topK.intValue(), revision.bigIntegerValue());
            if (!validator.validate(settings).isEmpty()) {
                throw new KbFailure(PARAM_INVALID);
            }
            safe.put("topK", settings.topK());
            safe.put("expectedRevision", settings.expectedRevision());
        }
        return safe;
    }

    private static boolean containsSubjectField(JsonNode input) {
        var fields = input.fieldNames();
        while (fields.hasNext()) {
            if (SUBJECT_HEADER.equalsIgnoreCase(fields.next())) {
                return true;
            }
        }
        for (JsonNode child : input) {
            if (containsSubjectField(child)) {
                return true;
            }
        }
        return false;
    }

    private record SettingsUpdate(@Min(1) @Max(20) int topK, @Positive BigInteger expectedRevision) {
    }
}
