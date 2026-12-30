package com.industrialai.kb.system;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.security.SecureRandom;
import java.time.Clock;
import java.time.Instant;
import java.util.ArrayDeque;
import java.util.ArrayList;
import java.util.Base64;
import java.util.Deque;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.UUID;

import com.industrialai.kb.common.security.DevAccess.WebBinding;

/**
 * 只保存本次管理台进程的会话与最近操作。上游登记和管理权限仍须由入口逐请求复核。
 * 会话密钥仅在创建时交给调用方，后续通过摘要匹配。公开编号只用于选择待下线的会话。
 */
final class SessionMonitor {

    sealed interface Settings permits Policy, TenantSettings {
    }

    /** 只有平台管理匿名登录保护，租户管理员只能读写自己空间的会话限制。 */
    record TenantSettings(int idleMinutes, int sessionMinutes, int maxSessions) implements Settings {
        Policy policy() {
            Policy defaults = Policy.defaults();
            return new Policy(idleMinutes, sessionMinutes, maxSessions, defaults.failureLimit(), defaults.lockSeconds());
        }
    }

    record Policy(int idleMinutes, int sessionMinutes, int maxSessions, int failureLimit, int lockSeconds) implements Settings {
        TenantSettings tenantSettings() {
            return new TenantSettings(idleMinutes, sessionMinutes, maxSessions);
        }

        static Policy defaults() {
            return new Policy(30, 480, 5, 5, 60);
        }
    }

    record Online(String publicId, String actor, String loginAt, String lastActiveAt, String expiresAt, boolean current, String client) {
    }

    record Event(long sequence, String time, String actor, String method, String resource, String decision,
            String traceId, long elapsedMs, HttpInfo http) {
    }

    /** 只保留明确允许的报文元数据，不复制请求头和响应头的原始值。 */
    record HttpInfo(int status, boolean json, boolean versioned, boolean noStore, boolean nosniff) {
    }

    record View(List<Online> sessions, List<Event> logs) {
    }

    private static final Set<String> METHODS = Set.of("GET", "POST", "PUT", "DELETE");
    private static final Set<String> RESOURCES = Set.of("login", "logout", "online", "logs", "security", "snapshot",
            "users", "roles", "departments", "menus", "dictionaries", "settings", "profile", "branding",
            "storage", "files", "notices", "imports", "inbox", "grants", "options",
            "applications", "open", "tasks", "generator", "preview", "archive", "plans", "tenants", "sms", "mail", "clients",
            "uploads", "avatar", "brandImages", "smsLogs", "accountPolicy", "password", "resets", "refresh", "objectStore");
    private static final Set<String> DECISIONS = Set.of("OK", "BAD_REQUEST", "UNAUTHENTICATED", "FORBIDDEN",
            "NOT_FOUND", "CONFLICT", "REVISION_REQUIRED", "REVISION_CONFLICT", "PARAM_INVALID", "UNAVAILABLE",
            "SESSION_EXPIRED", "PASSWORD_INVALID", "PASSWORD_EXPIRED", "CAPTCHA_REQUIRED", "RATE_LIMITED", "CAPACITY_LIMIT", "TOO_LARGE", "INTERNAL_ERROR");
    private static final int LOG_LIMIT = 500;
    private static final SecureRandom RANDOM = new SecureRandom();

    private final Clock clock;
    private final List<Session> sessions = new ArrayList<>();
    private final Deque<Event> logs = new ArrayDeque<>();
    private final Map<String, String> aliases = new HashMap<>();
    private Policy policy = Policy.defaults();
    private List<ClientPolicy> clients = ClientPolicy.DEFAULTS;
    private Instant lockedUntil;
    private int consecutiveFailures;
    private long sequence;
    private long nextAlias;

    SessionMonitor(Clock clock) {
        this.clock = clock;
    }

    static void validate(Policy policy) {
        if (policy == null || policy.idleMinutes < 1 || policy.idleMinutes > 480
                || policy.sessionMinutes < 5 || policy.sessionMinutes > 480 || policy.idleMinutes > policy.sessionMinutes
                || policy.maxSessions < 1 || policy.maxSessions > 10 || policy.failureLimit < 3 || policy.failureLimit > 10
                || policy.lockSeconds < 10 || policy.lockSeconds > 300) {
            throw SystemFailure.invalid("请核对登录策略范围，空闲时限不能超过会话总时长");
        }
    }

    /** 只接受完整策略。新上限立即作用于已有会话，放宽时限不能恢复此前已过期的会话。 */
    synchronized void configure(Policy updated) {
        configure(updated, clients);
    }

    synchronized void configure(Policy updated, List<ClientPolicy> clientPolicies) {
        validate(updated);
        ClientPolicy.validate(clientPolicies);
        Instant now = clock.instant();
        expire(now);
        if (policy.equals(updated) && clients.equals(clientPolicies)) {
            return;
        }
        policy = updated;
        clients = List.copyOf(clientPolicies);
        expire(now);
        Map<String, Integer> counts = new HashMap<>();
        for (int i = sessions.size() - 1; i >= 0; i--) {
            Session session = sessions.get(i);
            if (counts.merge(session.subject, 1, Integer::sum) > policy.maxSessions) {
                sessions.remove(i);
            }
        }
        if (lockedUntil == null && consecutiveFailures >= policy.failureLimit) {
            lockedUntil = now.plusSeconds(policy.lockSeconds);
        }
    }

    /** 登记核验前尚无可信身份，限制整个本机管理台的新登录，不影响已登录会话和知识库访问。 */
    synchronized void beforeLogin() {
        if (lockedUntil != null) {
            if (clock.instant().isBefore(lockedUntil)) {
                throw new SystemFailure(429, "RATE_LIMITED", "连续登录失败，请稍后再试");
            }
            lockedUntil = null;
            consecutiveFailures = 0;
        }
    }

    synchronized void loginSucceeded() {
        consecutiveFailures = 0;
    }

    synchronized void loginFailed() {
        // 仅由入口在身份验证失败后调用，限流期间的新请求不能延长已有锁定。
        if (lockedUntil == null && ++consecutiveFailures >= policy.failureLimit) {
            lockedUntil = clock.instant().plusSeconds(policy.lockSeconds);
        }
    }

    synchronized String login(String subject, String displayName) {
        return login(subject, displayName, "web");
    }

    synchronized String login(String subject, String displayName, String client) {
        return issue(subject, displayName, client).access();
    }

    record Tokens(String access, String refresh) {
        @Override
        public String toString() {
            return "Tokens[redacted]";
        }
    }

    synchronized Tokens issue(String subject, String displayName, String client) {
        return issue(subject, displayName, client, null);
    }

    synchronized Tokens issue(String subject, String displayName, String client, WebBinding binding) {
        beforeLogin();
        if (binding != null && (!"web".equals(client) || !binding.subject().toString().equals(subject))) {
            throw invalidSession();
        }
        if (!ClientPolicy.find(clients, client).enabled()) {
            throw SystemFailure.denied();
        }
        if (subject == null || subject.isBlank()) {
            throw invalidSession();
        }
        Instant now = clock.instant();
        expire(now);
        List<Session> existing = sessions.stream().filter(session -> session.subject.equals(subject)).toList();
        if (existing.size() >= policy.maxSessions) {
            sessions.remove(existing.get(0));
        } else if (sessions.size() >= 256) {
            throw new SystemFailure(429, "CAPACITY_LIMIT", "在线会话已满，请稍后再试");
        }
        // 姓名可由用户填写，可能包含敏感内容。在线列表和日志都只使用本轮分配的别名。
        if (!aliases.containsKey(subject)) {
            if (aliases.size() >= 256) {
                aliases.keySet().removeIf(key -> sessions.stream().noneMatch(session -> session.subject.equals(key)));
            }
            aliases.put(subject, "用户 " + ++nextAlias);
        }
        Session session = new Session(subject, now, client, binding);
        Tokens tokens = session.rotate();
        sessions.add(session);
        loginSucceeded();
        return tokens;
    }

    /** 只有明确使用账号和密码建立的会话，才允许单独使用会话头。 */
    synchronized WebBinding binding(String secret, boolean refresh) {
        if (secret == null || secret.length() != 43) {
            return null;
        }
        expire(clock.instant());
        byte[] supplied = digest(secret);
        for (Session session : sessions) {
            if (session.binding != null && MessageDigest.isEqual(refresh ? session.refreshProof : session.proof, supplied)) {
                return session.binding;
            }
        }
        return null;
    }

    /** 两个令牌一起失效和轮换，同一刷新令牌并发使用时只有首次成功；不重置登录总时长。 */
    synchronized Tokens refresh(String subject, String client, String refresh) {
        Instant now = clock.instant();
        expire(now);
        if (refresh != null && refresh.length() == 43) {
            byte[] supplied = digest(refresh);
            for (Session session : sessions) {
                if (session.subject.equals(subject) && session.client.equals(client)
                        && MessageDigest.isEqual(session.refreshProof, supplied)) {
                    session.lastActive = now;
                    return session.rotate();
                }
            }
        }
        throw invalidSession();
    }

    synchronized void require(String subject, String secret) {
        require(subject, secret, "web");
    }

    synchronized void require(String subject, String secret, String client) {
        Instant now = clock.instant();
        Session session = owned(subject, secret, now);
        if (!session.client.equals(client)) {
            throw invalidSession();
        }
        session.lastActive = now;
    }

    synchronized String sessionId(String subject, String secret) {
        return owned(subject, secret, clock.instant()).publicId;
    }

    synchronized void logout(String subject, String secret) {
        sessions.remove(owned(subject, secret, clock.instant()));
    }

    synchronized void endSessions() {
        sessions.clear();
    }

    synchronized void revoke(String subject) {
        sessions.removeIf(session -> session.subject.equals(subject));
    }

    synchronized void kick(String publicId, String currentSecret) {
        Session current = find(currentSecret, clock.instant());
        if (current.publicId.equals(publicId)) {
            throw SystemFailure.conflict("当前会话请使用退出按钮");
        }
        if (!sessions.removeIf(session -> session.publicId.equals(publicId))) {
            throw SystemFailure.missing();
        }
    }

    /** 每次调用只接受固定词表和服务端生成的追踪号，避免把任意请求字段带入日志或导出。 */
    synchronized void track(String subject, String method, String resource, String decision, String traceId, long elapsedMs) {
        track(subject, method, resource, decision, traceId, elapsedMs, null);
    }

    synchronized void track(String subject, String method, String resource, String decision,
            String traceId, long elapsedMs, HttpInfo http) {
        String actor = subject == null && "open".equals(resource) && "OK".equals(decision)
                ? "应用" : aliases.getOrDefault(subject, "未登录");
        String trace = traceId != null && !traceId.equals(subject)
                && traceId.matches("[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}") ? traceId : "";
        logs.addFirst(new Event(++sequence, clock.instant().toString(), actor,
                method != null && METHODS.contains(method) ? method : "UNKNOWN",
                resource != null && RESOURCES.contains(resource) ? resource : "unknown",
                decision != null && DECISIONS.contains(decision) ? decision : "UNKNOWN", trace, Math.max(0, elapsedMs), http));
        if (logs.size() > LOG_LIMIT) {
            logs.removeLast();
        }
    }

    /** 入口仅对已认证管理员调用。返回不可变投影，不持有原始会话引用。 */
    synchronized View view(String currentSecret) {
        Session current = find(currentSecret, clock.instant());
        var online = sessions.stream().map(session -> new Online(session.publicId, aliases.get(session.subject),
                session.started.toString(), session.lastActive.toString(), expiresAt(session).toString(),
                current == session, session.client)).toList();
        return new View(online, List.copyOf(logs));
    }

    private Session owned(String subject, String secret, Instant now) {
        Session session = find(secret, now);
        if (!session.subject.equals(subject)) {
            throw invalidSession();
        }
        return session;
    }

    private Session find(String secret, Instant now) {
        expire(now);
        if (secret != null && secret.length() == 43) {
            byte[] proof = digest(secret);
            for (Session session : sessions) {
                if (MessageDigest.isEqual(session.proof, proof)) {
                    return session;
                }
            }
        }
        throw invalidSession();
    }

    private static SystemFailure invalidSession() {
        return new SystemFailure(401, "SESSION_EXPIRED", "会话已失效，请重新登录");
    }

    private static byte[] digest(String secret) {
        try {
            return MessageDigest.getInstance("SHA-256").digest(secret.getBytes(StandardCharsets.UTF_8));
        } catch (NoSuchAlgorithmException unavailable) {
            throw new IllegalStateException("会话校验不可用");
        }
    }

    private void expire(Instant now) {
        // 本机时钟回拨时不延长会话。准确到达任一截止时刻就不再接受请求。
        sessions.removeIf(session -> !ClientPolicy.find(clients, session.client).enabled()
                || now.isBefore(session.lastActive) || !now.isBefore(expiresAt(session)));
    }

    private Instant expiresAt(Session session) {
        var client = ClientPolicy.find(clients, session.client);
        Instant idle = session.lastActive.plusSeconds(Math.min(policy.idleMinutes, client.idleMinutes()) * 60L);
        Instant absolute = session.started.plusSeconds(Math.min(policy.sessionMinutes, client.sessionMinutes()) * 60L);
        return idle.isBefore(absolute) ? idle : absolute;
    }

    private static final class Session {
        private final String publicId = UUID.randomUUID().toString();
        private final String subject;
        private final String client;
        private final WebBinding binding;
        private byte[] proof;
        private byte[] refreshProof;
        private final Instant started;
        private Instant lastActive;

        private static String randomToken() {
            byte[] random = new byte[32];
            RANDOM.nextBytes(random);
            return Base64.getUrlEncoder().withoutPadding().encodeToString(random);
        }

        Tokens rotate() {
            Tokens tokens = new Tokens(randomToken(), randomToken());
            proof = digest(tokens.access());
            refreshProof = digest(tokens.refresh());
            return tokens;
        }

        Session(String subject, Instant started, String client, WebBinding binding) {
            this.binding = binding;
            this.client = client;
            this.subject = subject;
            this.started = started;
            this.lastActive = started;
        }
    }
}
