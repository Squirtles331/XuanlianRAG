package com.industrialai.kb.system;

import java.security.GeneralSecurityException;
import java.security.MessageDigest;
import java.security.SecureRandom;
import java.time.Instant;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Base64;
import java.util.HashMap;
import java.util.List;
import java.util.Map;

import javax.crypto.SecretKeyFactory;
import javax.crypto.spec.PBEKeySpec;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import com.industrialai.kb.common.util.ProtocolJson;

/**
 * 在管理台登记凭据基础上增加可选的个人密码。密码不能代替已登记身份或知识库委派。
 * 只持久化带独立盐的派生值，登录及策略视图不返回派生值或历史材料。
 */
final class AccountGuard {
    private static final SecureRandom RANDOM = new SecureRandom();
    static final Policy DEFAULTS = new Policy(12, 90, 3, 5, 60, false);

    record Policy(int minLength, int validityDays, int history, int maxFailures, int lockSeconds, boolean captcha) {
    }

    record Hash(String salt, String value) {
        @Override
        public String toString() {
            return "Hash[redacted]";
        }
    }

    record Entry(List<Hash> hashes, String changedAt, boolean temporary) {
        Entry {
            hashes = List.copyOf(hashes);
        }

        boolean expired(Policy policy, Instant now) {
            Instant start = Instant.parse(changedAt);
            return temporary || start.isAfter(now) || !now.isBefore(start.plusSeconds(policy.validityDays() * 86400L));
        }
    }

    record State(Policy policy, Map<String, Entry> entries, Map<String, String> usernames) {
        State {
            entries = Map.copyOf(entries);
            usernames = Map.copyOf(usernames);
        }

        static State empty() {
            return new State(DEFAULTS, Map.of(), Map.of());
        }

        @Override
        public String toString() {
            return "AccountGuard.State[redacted]";
        }
    }

    record View(String username, boolean configured, String expiresAt, int minLength, int history, Policy policy) {
    }

    record Password(String current, String replacement) {
        @Override
        public String toString() {
            return "Password[redacted]";
        }
    }

    record Reset(String replacement) {
        @Override
        public String toString() {
            return "Reset[redacted]";
        }
    }

    static View view(State state, String actor, boolean admin, Instant now) {
        Entry entry = state.entries().get(actor);
        Policy policy = state.policy();
        String expires = entry == null ? "" : Instant.parse(entry.changedAt())
                .plusSeconds(policy.validityDays() * 86400L).toString();
        return new View(state.usernames().getOrDefault(actor, ""), entry != null, expires, policy.minLength(), policy.history(), admin ? policy : null);
    }

    static void validate(SystemState space) {
        var policy = space.accounts().policy();
        if (policy.minLength() < 10 || policy.minLength() > 64 || policy.validityDays() < 1
                || policy.validityDays() > 365 || policy.history() < 1 || policy.history() > 5
                || policy.maxFailures() < 3 || policy.maxFailures() > 10
                || policy.lockSeconds() < 10 || policy.lockSeconds() > 900) {
            throw SystemFailure.invalid("请核对密码长度、有效期、历史次数和临时锁定策略");
        }
        var names = space.accounts().usernames();
        if (!space.accounts().entries().keySet().containsAll(names.keySet())
                || names.values().stream().distinct().count() != names.size()) {
            throw SystemFailure.conflict("同一空间的账号须唯一且已设置密码");
        }
        names.forEach((actor, name) -> validateName(space, actor, name));
        for (var pair : space.accounts().entries().entrySet()) {
            var entry = pair.getValue();
            String actor = pair.getKey();
            if (!actor.equals(space.owner()) && space.users().stream().noneMatch(u -> u.id().equals(actor))
                    || entry.hashes().isEmpty() || entry.hashes().size() > 5) {
                throw SystemFailure.invalid("账号密码绑定无效");
            }
            Instant.parse(entry.changedAt()).plusSeconds(365L * 86400);
            for (var h : entry.hashes()) {
                if (!h.salt().matches("[A-Za-z0-9+/]{22}==") || !h.value().matches("[A-Za-z0-9+/]{43}=")) {
                    throw SystemFailure.invalid("本机密码记录格式无效");
                }
            }
        }
    }

    static State remove(State state, String id) {
        var entries = new HashMap<>(state.entries());
        entries.remove(id);
        var names = new HashMap<>(state.usernames());
        names.remove(id);
        return new State(state.policy(), entries, names);
    }

    static State change(SystemState space, String actor, String method, String section,
            String id, JsonNode input, Instant now) {
        State state = space.accounts();
        if ("accountPolicy".equals(section) && id == null && ("PUT".equals(method) || "DELETE".equals(method))) {
            Policy policy = "DELETE".equals(method) ? DEFAULTS : SystemService.parse(input, Policy.class);
            return new State(policy, state.entries(), state.usernames());
        }
        if (!"PUT".equals(method)) {
            throw SystemFailure.missing();
        }
        // 原凭据登录的密码只作附加验证。明确提交用户名才开通独立的账号登录。
        if (input instanceof ObjectNode object && object.has("username")) {
            var copy = object.deepCopy();
            String username = copy.remove("username").textValue();
            String target = "resets".equals(section) ? id : actor;
            validateName(space, target, username);
            var names = new HashMap<>(state.usernames());
            names.put(target, username);
            state = new State(state.policy(), state.entries(), names);
            input = copy;
        }
        if ("resets".equals(section) && id != null) {
            if (!space.owner().equals(actor) || space.users().stream().noneMatch(user -> user.id().equals(id))) {
                throw SystemFailure.missing();
            }
            return set(state, id, SystemService.parse(input, Reset.class).replacement(), true, now);
        }
        if (!"password".equals(section) || id != null) {
            throw SystemFailure.missing();
        }
        var password = SystemService.parse(input, Password.class);
        verify(state, actor, password.current());
        return set(state, actor, password.replacement(), false, now);
    }

    private static void validateName(SystemState space, String actor, String username) {
        if (actor == null || username == null || !username.matches("[a-z][a-z0-9._-]{2,31}")
                || username.equals("admin") && !space.owner().equals(actor)) {
            throw SystemFailure.invalid("账号为 3 至 32 位小写字母、数字、点、下划线或短横线，以字母开头，admin 仅限管理员");
        }
    }

    /** 未命中账号也进行一次有界的口令派生，避免快速返回直接暴露租户和账号是否存在。 */
    static void unknown(String password) {
        byte[] proof = derive(password, new byte[16]);
        Arrays.fill(proof, (byte) 0);
    }

    static void verify(State state, String actor, String password) {
        Entry entry = state.entries().get(actor);
        if (password.length() > 128 || (entry == null ? !password.isEmpty() : !matches(password, entry.hashes().get(0)))) {
            throw new SystemFailure(401, "PASSWORD_INVALID", "请核对本机管理密码");
        }
    }

    private static State set(State state, String actor, String replacement, boolean temporary, Instant now) {
        Policy policy = state.policy();
        if (!ProtocolJson.textWithin(replacement, policy.minLength(), 128) || replacement.length() > 128
                || replacement.codePoints().anyMatch(c -> Character.isWhitespace(c) || Character.isISOControl(c))
                || replacement.codePoints().noneMatch(Character::isLetter)
                || replacement.codePoints().noneMatch(Character::isDigit)) {
            throw SystemFailure.invalid("密码需同时包含字母和数字，不含空白，长度为 " + policy.minLength() + " 至 128 位");
        }
        var old = state.entries().get(actor);
        List<Hash> hashes = old == null ? List.of() : old.hashes();
        if (hashes.stream().limit(policy.history()).anyMatch(hash -> matches(replacement, hash))) {
            throw SystemFailure.invalid("不能重复使用近期密码");
        }
        byte[] salt = new byte[16];
        RANDOM.nextBytes(salt);
        var recent = new ArrayList<Hash>();
        recent.add(new Hash(Base64.getEncoder().encodeToString(salt),
                Base64.getEncoder().encodeToString(derive(replacement, salt))));
        recent.addAll(hashes.subList(0, Math.min(4, hashes.size())));
        var entries = new HashMap<>(state.entries());
        entries.put(actor, new Entry(recent, now.toString(), temporary));
        return new State(policy, entries, state.usernames());
    }

    private static boolean matches(String password, Hash hash) {
        byte[] proof = derive(password, Base64.getDecoder().decode(hash.salt()));
        try {
            return MessageDigest.isEqual(proof, Base64.getDecoder().decode(hash.value()));
        } finally {
            Arrays.fill(proof, (byte) 0);
        }
    }

    private static byte[] derive(String password, byte[] salt) {
        char[] chars = password.toCharArray();
        var spec = new PBEKeySpec(chars, salt, 600_000, 256);
        try {
            return SecretKeyFactory.getInstance("PBKDF2WithHmacSHA256").generateSecret(spec).getEncoded();
        } catch (GeneralSecurityException unavailable) {
            throw new IllegalStateException("本机密码校验不可用");
        } finally {
            Arrays.fill(chars, (char) 0);
            spec.clearPassword();
        }
    }

    /** 只在可信登记主体已确定后计数，按主体独立限流。失败响应不会延长既有锁定。 */
    private record Attempt(int count, Instant until) {
    }

    private final Map<String, Attempt> attempts = new HashMap<>();

    void check(String actor, Instant now) {
        var attempt = attempts.get(actor);
        if (attempt != null && attempt.until() != null) {
            if (now.isBefore(attempt.until())) {
                throw new SystemFailure(429, "RATE_LIMITED", "本机管理密码暂时锁定，请稍后重试");
            }
            clear(actor);
        }
    }

    void failure(String actor, Policy policy, Instant now) {
        int count = attempts.getOrDefault(actor, new Attempt(0, null)).count() + 1;
        attempts.put(actor, new Attempt(count, count >= policy.maxFailures() ? now.plusSeconds(policy.lockSeconds()) : null));
    }

    void clear(String actor) {
        attempts.remove(actor);
    }
}
