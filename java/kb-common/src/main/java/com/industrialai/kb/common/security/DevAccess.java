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
    private final boolean systemEnabled;

    public DevAccess(Path directory, Path file, Clock clock) {
        this(directory, file, clock, false);
    }

    public DevAccess(Path directory, Path file, Clock clock, boolean systemEnabled) {
        this.systemEnabled = systemEnabled;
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
        return readRegistry().stream().anyMatch(entry -> entry.delegation != null && entry.subject.equals(subject));
    }

    /** 管理台专属身份没有委派，不能被 authenticate 方法返回给知识库客户端。 */
    public SystemIdentity systemIdentity(List<String> values) {
        Entry entry = authenticateEntry(values, true);
        return new SystemIdentity(entry.subject, entry.client);
    }

    /** 客户端类型取自受信任的登记项，不接受浏览器申报的类型。 */
    public record SystemIdentity(UUID subject, String client) {
        @Override
        public String toString() {
            return "SystemIdentity[redacted]";
        }
    }

    /**
     * 账号登录只允许使用本机登记中当前有效的 Web 身份。绑定值仅驻留服务端会话，
     * 不向浏览器下发原登记令牌或知识库委派。更换登记、撤权或过期后须重新登录。
     */
    public WebBinding webBinding(UUID subject) {
        if (systemEnabled) {
            var entries = readRegistry();
            var now = clock.instant();
            for (Entry entry : entries) {
                if (entry.subject.equals(subject) && entry.client.equals("web") && entry.browser.validAt(now)
                        && (entry.delegation == null || entry.delegation.validAt(now))) {
                    return new WebBinding(subject, entry.browser.token);
                }
            }
        }
        throw new AccessFailure(AccessFailure.Reason.UNAUTHENTICATED);
    }

    public static final class WebBinding {
        private final UUID subject;
        private final byte[] proof;

        private WebBinding(UUID subject, String token) {
            this.subject = subject;
            try {
                this.proof = MessageDigest.getInstance("SHA-256").digest(token.getBytes(StandardCharsets.US_ASCII));
            } catch (java.security.NoSuchAlgorithmException unavailable) {
                throw new AccessFailure(AccessFailure.Reason.UNAVAILABLE);
            }
        }

        public UUID subject() {
            return subject;
        }

        public void verify(DevAccess access) {
            if (!MessageDigest.isEqual(proof, access.webBinding(subject).proof)) {
                throw new AccessFailure(AccessFailure.Reason.UNAUTHENTICATED);
            }
        }
    }

    public boolean systemRegistered(UUID subject) {
        return readRegistry().stream().anyMatch(entry -> entry.subject.equals(subject));
    }

    public Identity authenticate(List<String> values) {
        Entry entry = authenticateEntry(values, false);
        return new Identity(entry.subject, entry.delegation.token);
    }

    private Entry authenticateEntry(List<String> values, boolean systemRequest) {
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
                if (entry.delegation == null && !systemRequest) {
                    throw new AccessFailure(AccessFailure.Reason.UNAUTHENTICATED);
                }
                if (entry.delegation != null && !entry.delegation.validAt(now)) {
                    throw new AccessFailure(AccessFailure.Reason.UNAVAILABLE);
                }
                return entry;
            }
        }
        throw new AccessFailure(AccessFailure.Reason.UNAUTHENTICATED);
    }

    private List<Entry> readRegistry() {
        byte[] payload = null;
        try {
            payload = registry.read();
            JsonNode data = ProtocolJson.read(new ByteArrayInputStream(payload), PrivateRegistry.LIMIT);
            boolean extended = systemEnabled && data.has("systemUsers");
            if (!data.isObject() || data.size() != (extended ? 2 : 1) || !data.path("users").isArray()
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
                entries.add(new Entry(subject, browser, delegation, "web"));
            }
            if (extended) {
                // 新登记只面向管理台，不认可委派字段。两类主体和全部令牌共用唯一性约束。
                JsonNode extras = data.get("systemUsers");
                if (!extras.isArray() || extras.isEmpty() || extras.size() > 32) {
                    throw new IllegalArgumentException();
                }
                for (JsonNode user : extras) {
                    String id = text(user, "subject");
                    UUID subject = ProtocolJson.uuid(id);
                    Credential browser = credential(user.path("browser"), "kb-system");
                    boolean multiple = user.has("mobile") && user.has("terminal");
                    if (!user.isObject() || user.size() != (multiple ? 4 : 2) || !subject.toString().equals(id)
                            || !subjects.add(subject) || !tokens.add(browser.token)) {
                        throw new IllegalArgumentException();
                    }
                    entries.add(new Entry(subject, browser, null, "web"));
                    if (multiple) {
                        for (String client : List.of("mobile", "terminal")) {
                            var alternate = credential(user.get(client), "kb-system-" + client);
                            if (!tokens.add(alternate.token)) {
                                throw new IllegalArgumentException();
                            }
                            entries.add(new Entry(subject, alternate, null, client));
                        }
                    }
                }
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

    private record Entry(UUID subject, Credential browser, Credential delegation, String client) {
    }

    private record Credential(String token, Instant notBefore, Instant expiresAt, boolean active) {
        boolean validAt(Instant now) {
            return active && !now.isBefore(notBefore) && now.isBefore(expiresAt);
        }
    }
}
