package com.industrialai.kb.system;

import static com.industrialai.kb.system.SystemFailure.conflict;
import static com.industrialai.kb.system.SystemFailure.invalid;
import static com.industrialai.kb.system.SystemFailure.missing;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.security.SecureRandom;
import java.text.Normalizer;
import java.time.Instant;
import java.time.OffsetDateTime;
import java.time.format.DateTimeParseException;
import java.util.ArrayList;
import java.util.Base64;
import java.util.HashSet;
import java.util.HexFormat;
import java.util.List;
import java.util.Locale;
import java.util.Set;
import java.util.UUID;
import java.util.regex.Pattern;

import com.fasterxml.jackson.databind.JsonNode;
import com.industrialai.kb.common.util.ProtocolJson;

/**
 * 本机只读接口的应用登记、密钥签发和逐次授权。
 *
 * <p>应用不能代表管理主体登录。只有管理员的创建或重置响应含新密钥，
 * 持久化记录只保存随机密钥的摘要，管理列表也不返回摘要。
 */
final class ApplicationCenter {

    private static final SecureRandom RANDOM = new SecureRandom();
    private static final Pattern ACCESS_KEY = Pattern.compile("[A-Za-z0-9_-]{24}");
    private static final Pattern SECRET_KEY = Pattern.compile("[A-Za-z0-9_-]{43}");
    private static final Pattern DIGEST = Pattern.compile("[a-f0-9]{64}");
    private static final Set<String> SCOPES = Set.of("status", "dictionaries");
    private static final int MAX_APPLICATIONS = 128;
    private static final int MAX_DICTIONARIES = 32;

    private ApplicationCenter() {
    }

    record State(List<Entry> items) {
        State {
            items = List.copyOf(items);
        }

        static State empty() {
            return new State(List.of());
        }
    }

    record Entry(Item application, String secretDigest) {
        @Override
        public String toString() {
            return "Entry[已隐藏]";
        }
    }

    record Item(String id, String name, boolean enabled, String expiresAt, List<String> scopes,
            List<String> dictionaryIds, String accessKey, String createdAt, String rotatedAt) {
        Item {
            scopes = List.copyOf(scopes);
            dictionaryIds = List.copyOf(dictionaryIds);
        }

        @Override
        public String toString() {
            return "Item[已隐藏]";
        }
    }

    record View(List<Item> items) {
    }

    record Issued(String accessKey, String secretKey) {
        @Override
        public String toString() {
            return "Issued[已隐藏]";
        }
    }

    record Change(State state, Issued issued) {
    }

    private record Input(String name, boolean enabled, String expiresAt, List<String> scopes,
            List<String> dictionaryIds) {
        Input {
            scopes = List.copyOf(scopes);
            dictionaryIds = List.copyOf(dictionaryIds);
        }
    }

    static View view(State state) {
        return new View(state.items().stream().map(Entry::application).toList());
    }

    /** 快照允许保留已过期的应用和已停用的字典关联，拒绝悬空引用以防同名重建后继承授权。 */
    static void validate(State state, SystemState system) {
        if (state.items().size() > MAX_APPLICATIONS) {
            throw conflict("应用数量已达到 128 个上限");
        }
        Set<String> ids = new HashSet<>();
        Set<String> names = new HashSet<>();
        Set<String> keys = new HashSet<>();
        Set<String> dictionaries = new HashSet<>();
        system.dictionaries().forEach(dictionary -> dictionaries.add(dictionary.id()));
        for (Entry entry : state.items()) {
            Item app = entry.application();
            try {
                if (!ProtocolJson.uuid(app.id()).toString().equals(app.id())) {
                    throw invalid("应用标识无效");
                }
            } catch (IllegalArgumentException malformed) {
                throw invalid("应用标识无效");
            }
            if (!ACCESS_KEY.matcher(app.accessKey()).matches() || !DIGEST.matcher(entry.secretDigest()).matches()
                    || !ids.add(app.id()) || !keys.add(app.accessKey())) {
                throw invalid("应用标识或密钥记录无效");
            }
            if (!ProtocolJson.textWithin(app.name(), 1, 48) || !app.name().equals(ProtocolJson.trimQuestion(app.name()))
                    || app.name().codePoints().anyMatch(c -> Character.isISOControl(c)
                        || Character.getType(c) == Character.FORMAT)) {
                throw invalid("应用名称应为 1 至 48 个可见字符，首尾不能有空格");
            }
            if (!names.add(Normalizer.normalize(app.name(), Normalizer.Form.NFKC).toLowerCase(Locale.ROOT))) {
                throw conflict("应用名称已存在");
            }
            Instant created = timestamp(app.createdAt());
            Instant rotated = timestamp(app.rotatedAt());
            if (rotated.isBefore(created) || !timestamp(app.expiresAt()).isAfter(rotated)) {
                throw invalid("密钥有效期应晚于签发时间");
            }
            boolean readsDictionaries = app.scopes().contains("dictionaries");
            if (app.scopes().isEmpty() || !SCOPES.containsAll(app.scopes())
                    || new HashSet<>(app.scopes()).size() != app.scopes().size()
                    || readsDictionaries == app.dictionaryIds().isEmpty()
                    || app.dictionaryIds().size() > MAX_DICTIONARIES
                    || new HashSet<>(app.dictionaryIds()).size() != app.dictionaryIds().size()) {
                throw invalid("请核对授权范围，字典读取需选择 1 至 32 个不同字典");
            }
            if (!dictionaries.containsAll(app.dictionaryIds())) {
                throw conflict("请先移除应用中的关联字典");
            }
        }
    }

    /** 变更始终生成独立候选快照，提交失败时调用方必须丢弃随附的一次性签发结果。 */
    static Change change(SystemState state, String method, String id, JsonNode input, Instant now) {
        List<Entry> entries = new ArrayList<>(state.applications().items());
        Entry old = null;
        if (id != null) {
            old = entries.stream().filter(row -> row.application().id().equals(id))
                    .findFirst().orElseThrow(SystemFailure::missing);
        }
        boolean create = "POST".equals(method) && old == null;
        if ("DELETE".equals(method) && old != null && input == null) {
            entries.remove(old);
            return new Change(new State(entries), null);
        }
        if (!create && (!"PUT".equals(method) || old == null)) {
            throw missing();
        }
        if (input == null || !input.isObject()) {
            throw invalid("请填写应用信息");
        }
        boolean rotate = !create && input.size() == 1 && "rotate".equals(input.path("action").textValue());
        Item previous = create ? null : old.application();
        Input form = rotate
                ? new Input(previous.name(), previous.enabled(), previous.expiresAt(), previous.scopes(),
                        previous.dictionaryIds())
                : SystemService.parse(input, Input.class);
        if (!timestamp(form.expiresAt()).isAfter(now)) {
            throw invalid("请先设置晚于当前时间的有效期");
        }
        for (String dictionaryId : form.dictionaryIds()) {
            if ((create || !previous.dictionaryIds().contains(dictionaryId)) && !enabled(state, dictionaryId)) {
                throw invalid("只能新增对已启用字典的授权");
            }
        }
        String key = create ? randomKey(18) : previous.accessKey();
        Issued issued = create || rotate ? new Issued(key, randomKey(32)) : null;
        Item app = new Item(create ? UUID.randomUUID().toString() : id, form.name(), form.enabled(),
                form.expiresAt(), form.scopes(), form.dictionaryIds(), key, create ? now.toString() : previous.createdAt(),
                issued == null ? previous.rotatedAt() : now.toString());
        Entry updated = new Entry(app, issued == null ? old.secretDigest()
                : HexFormat.of().formatHex(digest(issued.secretKey())));
        if (create) {
            entries.add(0, updated);
        } else {
            entries.set(entries.indexOf(old), updated);
        }
        State next = new State(entries);
        validate(next, state);
        return new Change(next, issued);
    }

    /** 先校验凭据，再按当前快照检查具体权限；不存在、停用、过期和密钥不符返回相同错误。 */
    static void authorize(SystemState state, String accessKey, String secretKey, String dictionaryId, Instant now) {
        if (accessKey == null || !ACCESS_KEY.matcher(accessKey).matches()
                || secretKey == null || !SECRET_KEY.matcher(secretKey).matches()) {
            throw unauthenticated();
        }
        Entry entry = state.applications().items().stream()
                .filter(row -> row.application().accessKey().equals(accessKey)).findFirst().orElse(null);
        byte[] expected = entry == null ? new byte[32] : HexFormat.of().parseHex(entry.secretDigest());
        if (!MessageDigest.isEqual(expected, digest(secretKey)) || entry == null || !entry.application().enabled()
                || !now.isBefore(timestamp(entry.application().expiresAt()))) {
            throw unauthenticated();
        }
        Item app = entry.application();
        boolean allowed = dictionaryId == null ? app.scopes().contains("status")
                : app.scopes().contains("dictionaries") && app.dictionaryIds().contains(dictionaryId)
                    && enabled(state, dictionaryId);
        if (!allowed) {
            throw new SystemFailure(403, "FORBIDDEN", "应用未获此项读取权限");
        }
    }

    private static boolean enabled(SystemState state, String id) {
        return state.dictionaries().stream().anyMatch(row -> row.enabled() && row.id().equals(id));
    }

    private static Instant timestamp(String text) {
        try {
            // 限定四位年，确保浏览器与服务端都能读取、编辑到期时间。
            if (text.endsWith("Z") && text.length() <= 30 && text.indexOf('-') == 4) {
                return OffsetDateTime.parse(text).toInstant();
            }
        } catch (DateTimeParseException malformed) {
            // 统一处理，不回显请求内容。
        }
        throw invalid("应用时间必须为 UTC 时间");
    }

    private static String randomKey(int size) {
        byte[] bytes = new byte[size];
        RANDOM.nextBytes(bytes);
        return Base64.getUrlEncoder().withoutPadding().encodeToString(bytes);
    }

    private static byte[] digest(String secretKey) {
        try {
            return MessageDigest.getInstance("SHA-256").digest(secretKey.getBytes(StandardCharsets.US_ASCII));
        } catch (NoSuchAlgorithmException unavailable) {
            throw new IllegalStateException("无法使用密钥摘要算法");
        }
    }

    private static SystemFailure unauthenticated() {
        return new SystemFailure(401, "UNAUTHENTICATED", "应用凭据无效或已过期");
    }
}
