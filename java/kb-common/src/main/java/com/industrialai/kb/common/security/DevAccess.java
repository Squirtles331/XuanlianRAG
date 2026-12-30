package com.industrialai.kb.common.security;

import java.io.ByteArrayInputStream;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Path;
import java.security.MessageDigest;
import java.time.Clock;
import java.time.Instant;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.HashSet;
import java.util.List;
import java.util.Set;
import java.util.UUID;
import java.util.regex.Pattern;

import com.fasterxml.jackson.databind.JsonNode;
import com.industrialai.kb.common.exception.AccessFailure;
import com.industrialai.kb.common.util.ProtocolJson;

/**
 * 本地用户登记和独立委派的读取边界。
 *
 * <p>每次认证读取一份本机私有登记快照，便于原子替换并即时撤权。将已验证主体和
 * 对应委派绑定给客户端调用。登记不可读、无效或活动状态失效时拒绝业务。
 */
public final class DevAccess implements AutoCloseable {

    private static final Pattern TOKEN = Pattern.compile("[A-Za-z0-9_-]{32,256}");
    private static final String PURPOSE = "kb-local-development";
    private final PrivateRegistry registry;
    private final Clock clock;

    public DevAccess(Path directory, Path file, Clock clock) {
        this.registry = new PrivateRegistry(directory, file);
        this.clock = clock;
        try {
            readRegistry();
        } catch (RuntimeException failure) {
            registry.close();
            throw failure;
        }
    }

    @Override
    public void close() {
        registry.close();
    }

    /** 仅供启动时校验管理主体的登记关系，不返回任何凭据，也不替代逐请求认证。 */
    public boolean registered(UUID subject) {
        return readRegistry().stream().anyMatch(entry -> entry.subject.equals(subject));
    }

    public Identity authenticate(List<String> values) {
        if (values.size() != 1 || !values.get(0).regionMatches(true, 0, "Bearer ", 0, 7)) {
            throw new AccessFailure(AccessFailure.Reason.UNAUTHENTICATED);
        }
        String token = values.get(0).substring(7);
        if (!TOKEN.matcher(token).matches()) {
            throw new AccessFailure(AccessFailure.Reason.UNAUTHENTICATED);
        }
        List<Entry> entries = readRegistry();
        Instant now = clock.instant();
        for (Entry entry : entries) {
            if (MessageDigest.isEqual(entry.browser.token.getBytes(StandardCharsets.US_ASCII),
                    token.getBytes(StandardCharsets.US_ASCII)) && entry.browser.validAt(now)) {
                if (!entry.delegation.validAt(now)) {
                    throw new AccessFailure(AccessFailure.Reason.UNAVAILABLE);
                }
                return new Identity(entry.subject, entry.delegation.token);
            }
        }
        throw new AccessFailure(AccessFailure.Reason.UNAUTHENTICATED);
    }

    private List<Entry> readRegistry() {
        byte[] payload = null;
        try {
            payload = registry.read();
            JsonNode data = ProtocolJson.read(new ByteArrayInputStream(payload), PrivateRegistry.LIMIT);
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
            throw new AccessFailure(AccessFailure.Reason.UNAVAILABLE);
        } finally {
            if (payload != null) {
                Arrays.fill(payload, (byte) 0);
            }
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

    /** 仅允许校验成功的登记创建身份，避免 record 的默认字符串泄漏委派凭据。 */
    public static final class Identity {
        private final UUID subject;
        private final String delegationToken;

        private Identity(UUID subject, String delegationToken) {
            this.subject = subject;
            this.delegationToken = delegationToken;
        }

        public UUID subject() {
            return subject;
        }

        public String delegationToken() {
            return delegationToken;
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
