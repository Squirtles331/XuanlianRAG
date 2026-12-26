package com.industrialai.kb;

import static com.industrialai.kb.KbFailure.Code.UNAUTHENTICATED;
import static com.industrialai.kb.KbFailure.Code.UPSTREAM_UNAVAILABLE;

import java.io.IOException;
import java.io.InputStream;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.security.MessageDigest;
import java.time.Clock;
import java.time.Instant;
import java.util.ArrayList;
import java.util.HashSet;
import java.util.List;
import java.util.Set;
import java.util.UUID;
import java.util.regex.Pattern;

import com.fasterxml.jackson.databind.JsonNode;

/**
 * 本地用户登记和独立委派的读取边界。
 *
 * <p>每次认证读取一份本机私有登记快照，便于原子替换并即时撤权。将已验证主体和
 * 对应委派绑定给客户端调用。登记不可读、无效或活动状态失效时拒绝业务。
 */
final class DevAccess {

    private static final Pattern TOKEN = Pattern.compile("[A-Za-z0-9_-]{32,256}");
    private static final String PURPOSE = "kb-local-development";
    private final Path registry;
    private final Clock clock;

    DevAccess(Path registry, Clock clock) {
        if (!registry.isAbsolute()) {
            throw new IllegalStateException("Java 凭据登记必须是本机绝对路径");
        }
        this.registry = registry;
        this.clock = clock;
        if (!Files.isRegularFile(registry)) {
            throw new IllegalStateException("Java 凭据登记不可用");
        }
        readRegistry();
    }

    Identity authenticate(List<String> values) {
        if (values.size() != 1 || !values.get(0).regionMatches(true, 0, "Bearer ", 0, 7)) {
            throw new KbFailure(UNAUTHENTICATED);
        }
        String token = values.get(0).substring(7);
        if (!TOKEN.matcher(token).matches()) {
            throw new KbFailure(UNAUTHENTICATED);
        }
        Instant now = clock.instant();
        for (Entry entry : readRegistry()) {
            if (MessageDigest.isEqual(entry.browser.token.getBytes(StandardCharsets.US_ASCII),
                    token.getBytes(StandardCharsets.US_ASCII)) && entry.browser.validAt(now)) {
                if (!entry.delegation.validAt(now)) {
                    throw new KbFailure(UPSTREAM_UNAVAILABLE);
                }
                return new Identity(entry.subject, entry.delegation.token);
            }
        }
        throw new KbFailure(UNAUTHENTICATED);
    }

    private List<Entry> readRegistry() {
        try (InputStream input = Files.newInputStream(registry)) {
            JsonNode data = ProtocolJson.read(input, 16_384);
            if (!data.isObject() || data.size() != 1 || !data.path("users").isArray()
                    || data.path("users").size() != 2) {
                throw new IllegalArgumentException();
            }
            Set<String> tokens = new HashSet<>();
            Set<UUID> subjects = new HashSet<>();
            List<Entry> entries = new ArrayList<>(2);
            for (JsonNode user : data.path("users")) {
                String subjectText = text(user, "subject");
                UUID subject = ProtocolJson.uuid(subjectText);
                Credential browser = credential(user.path("browser"), "kb-bff");
                Credential delegation = credential(user.path("delegation"), "kb-python");
                if (!user.isObject() || user.size() != 3 || !subject.toString().equals(subjectText)
                        || !subjects.add(subject) || !tokens.add(browser.token) || !tokens.add(delegation.token)
                        || delegation.notBefore.isBefore(browser.notBefore)
                        || delegation.expiresAt.isAfter(browser.expiresAt)) {
                    throw new IllegalArgumentException();
                }
                entries.add(new Entry(subject, browser, delegation));
            }
            return entries;
        } catch (IOException | RuntimeException failedRegistry) {
            throw new KbFailure(UPSTREAM_UNAVAILABLE);
        }
    }

    private static Credential credential(JsonNode node, String audience) {
        String token = text(node, "token");
        Instant start = Instant.parse(text(node, "notBefore"));
        Instant end = Instant.parse(text(node, "expiresAt"));
        JsonNode active = node.path("active");
        if (!node.isObject() || node.size() != 6 || !TOKEN.matcher(token).matches()
                || !audience.equals(text(node, "audience")) || !PURPOSE.equals(text(node, "purpose"))
                || !active.isBoolean() || !start.isBefore(end)) {
            throw new IllegalArgumentException();
        }
        return new Credential(token, start, end, active.booleanValue());
    }

    private static String text(JsonNode node, String field) {
        JsonNode value = node.path(field);
        if (!value.isTextual()) {
            throw new IllegalArgumentException();
        }
        return value.textValue();
    }

    static final class Identity {
        final UUID subject;
        final String delegationToken;

        Identity(UUID subject, String delegationToken) {
            this.subject = subject;
            this.delegationToken = delegationToken;
        }
    }

    private record Entry(UUID subject, Credential browser, Credential delegation) {
    }

    private record Credential(String token, Instant notBefore, Instant expiresAt, boolean active) {
        boolean validAt(Instant now) {
            return active && !now.isBefore(notBefore) && now.isBefore(expiresAt);
        }
    }
}
