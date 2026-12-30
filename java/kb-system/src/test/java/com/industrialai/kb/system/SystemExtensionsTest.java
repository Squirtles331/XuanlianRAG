package com.industrialai.kb.system;

import static java.nio.file.attribute.AclEntryFlag.DIRECTORY_INHERIT;
import static java.nio.file.attribute.AclEntryFlag.FILE_INHERIT;
import static java.nio.file.attribute.AclEntryType.ALLOW;
import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

import java.io.ByteArrayInputStream;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.attribute.AclEntry;
import java.nio.file.attribute.AclEntryPermission;
import java.nio.file.attribute.AclFileAttributeView;
import java.time.Instant;
import java.util.Arrays;
import java.util.Base64;
import java.util.EnumSet;
import java.util.List;
import java.util.UUID;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ObjectNode;
import com.industrialai.kb.common.util.ProtocolJson;
import com.industrialai.kb.system.SystemPolicy.View;
import org.assertj.core.api.ThrowableAssert.ThrowingCallable;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;

/**
 * 通过 NTFS 私有快照验证管理台升级、个人数据隔离和跨集合批量操作。
 * 所有主体、资料和文件均为测试临时构造，重启时重新取得存储锁并读取原有字节。
 */
class SystemExtensionsTest {

    private static final ObjectMapper JSON = new ObjectMapper();
    private static final UUID ADMIN = UUID.randomUUID();
    private static final UUID FIRST = UUID.randomUUID();
    private static final UUID SECOND = UUID.randomUUID();
    private static final String LEGACY = """
            {"schema":1,"owner":"%s","revision":17,
             "settings":{"title":"旧版工作台","copyright":"","pageSize":20},
             "users":[],"roles":[],"departments":[],"menus":[],
             "dictionaries":[{"id":"phase","name":"阶段","enabled":true,
               "items":[{"label":"准备","value":"draft","sort":2,"enabled":true}]}]}
            """.formatted(ADMIN);
    private static final SystemState.Branding BRAND = new SystemState.Branding("cube", "purple");
    private static final SystemState.Storage STORAGE = new SystemState.Storage(false, 128, 256);
    private static final SessionMonitor.Policy SECURITY = new SessionMonitor.Policy(15, 90, 1, 4, 30);

    @TempDir
    Path temporary;
    private Path registry;
    private LocalSystemStore store;
    private SystemService service;

    @BeforeEach
    void start() throws IOException {
        Path directory = Files.createDirectory(temporary.resolve("system"));
        var acl = Files.getFileAttributeView(directory, AclFileAttributeView.class);
        acl.setAcl(List.of(AclEntry.newBuilder().setPrincipal(acl.getOwner()).setType(ALLOW)
                .setPermissions(EnumSet.allOf(AclEntryPermission.class)).setFlags(FILE_INHERIT, DIRECTORY_INHERIT)
                .build()));
        registry = Files.writeString(directory.resolve("registry.json"), "fixture");
        reopen();
    }

    private void reopen() {
        if (store != null) {
            store.close();
        }
        store = new LocalSystemStore(registry.getParent(), registry);
        service = new SystemService(store, ADMIN);
    }

    @AfterEach
    void release() {
        if (store != null) {
            store.close();
        }
    }

    @Test
    void legacyFileChangesOnlyOnSuccessfulCommitAndRetainsOldSettingsAfterRestart() throws IOException {
        byte[] original = LEGACY.getBytes(StandardCharsets.UTF_8);
        store.write(original);
        reopen();
        var restored = service.read(ADMIN);
        assertThat(restored.revision()).isEqualTo(17);
        assertThat(restored.settings().title()).isEqualTo("旧版工作台");
        assertThat(restored.dictionaries().get(0).items().get(0).color()).isEqualTo("blue");
        assertThat(restored.profile()).isEqualTo(SystemState.EMPTY_PROFILE);
        assertThat(restored.branding()).isEqualTo(SystemState.DEFAULT_BRANDING);
        assertThat(restored.storage()).isEqualTo(SystemState.DEFAULT_STORAGE);
        assertThat(restored.security()).isEqualTo(SessionMonitor.Policy.defaults());
        assertThat(restored.files().items()).isEmpty();
        assertThat(restored.notices().inbox()).isEmpty();
        reject(412, () -> service.change(ADMIN, 16, "PUT", "branding", null, JSON.valueToTree(BRAND)));
        assertThat(store.read()).isEqualTo(original);

        var updated = put(ADMIN, "branding", BRAND);
        assertThat(updated.revision()).isEqualTo(18);
        JsonNode disk = JSON.readTree(store.read());
        assertThat(disk.path("schema").intValue()).isEqualTo(SystemState.SCHEMA);
        assertThat(disk.at("/applications/items").isArray()).isTrue();
        assertThat(disk.at("/tasks/jobs").isArray()).isTrue();
        assertThat(disk.at("/generator/plans").isArray()).isTrue();
        assertThat(disk.at("/dictionaries/0/items/0/color").textValue()).isEqualTo("blue");
        reopen();
        assertThat(service.read(ADMIN)).isEqualTo(updated);
        assertThat(service.options(ADMIN, "phase").items()).containsExactly(new SystemService.Option("准备", "draft"));
    }

    @Test
    void incompleteForgedOrUnsupportedLegacyFilesFailClosedWithoutRewriting() throws IOException {
        ObjectNode extra = (ObjectNode) JSON.readTree(LEGACY);
        extra.putObject("profiles");
        ObjectNode missing = (ObjectNode) JSON.readTree(LEGACY);
        missing.remove("roles");
        ObjectNode newField = (ObjectNode) JSON.readTree(LEGACY);
        ((ObjectNode) newField.at("/dictionaries/0/items/0")).put("color", "purple");
        ObjectNode future = (ObjectNode) JSON.readTree(LEGACY);
        future.put("schema", SystemState.SCHEMA + 1);
        for (ObjectNode malformed : List.of(extra, missing, newField, future)) {
            byte[] bytes = JSON.writeValueAsBytes(malformed);
            store.write(bytes);
            assertThatThrownBy(() -> new SystemService(store, ADMIN)).isInstanceOf(IllegalStateException.class);
            assertThat(store.read()).isEqualTo(bytes);
        }
    }

    @Test
    void versionThreePreservesThePreviousStateUntilSuccessfulWriteAndRejectsInjectedSpaces() throws IOException {
        addUsers();
        ObjectNode versionThree = (ObjectNode) JSON.readTree(store.read());
        versionThree.put("schema", 3).remove(List.of("channels", "tenancy", "clients", "roleAccess", "images", "smsLogs", "accounts", "objectStores"));
        for (String section : List.of("channels", "tenancy", "clients")) {
            ObjectNode forged = versionThree.deepCopy();
            forged.putObject(section);
            byte[] input = JSON.writeValueAsBytes(forged);
            store.write(input);
            assertThatThrownBy(() -> new SystemService(store, ADMIN)).isInstanceOf(IllegalStateException.class);
            assertThat(store.read()).isEqualTo(input);
        }
        byte[] bytes = JSON.writeValueAsBytes(versionThree);
        store.write(bytes);
        reopen();
        assertThat(service.read(ADMIN).tenancy().plans()).isEmpty();
        assertThat(service.read(ADMIN).channels().mail()).isEmpty();
        assertThat(service.read(FIRST).tenancy()).isNull();
        assertThat(service.read(FIRST).channels()).isNull();
        reject(403, () -> change(FIRST, "POST", "plans", null, JSON.createObjectNode()));
        reject(403, () -> change(FIRST, "POST", "mail", null, JSON.createObjectNode()));
        assertThat(store.read()).isEqualTo(bytes);
        var updated = put(ADMIN, "branding", BRAND);
        assertThat(JSON.readTree(store.read()).path("schema").intValue()).isEqualTo(SystemState.SCHEMA);
        reopen();
        assertThat(service.read(ADMIN)).isEqualTo(updated);
    }

    @Test
    void versionTwoIsReadOnlyUntilTheFirstSuccessfulWriteAndCannotCarryNewData() throws IOException {
        addUsers();
        put(FIRST, "profile", new SystemState.Profile("小林", "", "", "green"));
        ObjectNode legacy = (ObjectNode) JSON.readTree(store.read());
        legacy.put("schema", 2).remove(List.of("applications", "tasks", "generator", "tenancy", "channels", "clients",
                "roleAccess", "images", "smsLogs", "accounts", "objectStores"));
        byte[] original = JSON.writeValueAsBytes(legacy);
        for (String key : List.of("applications", "tasks", "generator")) {
            ObjectNode forged = legacy.deepCopy();
            forged.putObject(key);
            byte[] invalid = JSON.writeValueAsBytes(forged);
            store.write(invalid);
            assertThatThrownBy(() -> new SystemService(store, ADMIN)).isInstanceOf(IllegalStateException.class);
            assertThat(store.read()).isEqualTo(invalid);
        }
        store.write(original);
        reopen();
        assertThat(service.read(ADMIN).tasks().jobs()).isEmpty();
        assertThat(service.read(FIRST).profile().nickname()).isEqualTo("小林");
        service.tick(Instant.now());
        reject(403, () -> change(FIRST, "POST", "generator", null, JSON.createObjectNode()));
        assertThat(store.read()).isEqualTo(original);
        var admin = put(ADMIN, "branding", BRAND);
        assertThat(admin.revision()).isEqualTo(legacy.get("revision").intValue() + 1);
        assertThat(JSON.readTree(store.read()).path("schema").intValue()).isEqualTo(SystemState.SCHEMA);
        reopen();
        assertThat(service.read(ADMIN)).isEqualTo(admin);
    }

    @Test
    void pendingBatchSurvivesRestartAndProgressCannotOverwriteOrInvalidateConfiguration() throws IOException {
        add("tasks", JSON.readTree("""
                {"name":"容量复核","handler":"storage","schedule":"fixed","expression":"3600","enabled":true}
                """));
        var job = service.read(ADMIN).tasks().jobs().get(0);
        var manual = change(ADMIN, "PUT", "tasks", job.id(), JSON.createObjectNode().put("action", "run"));
        int version = manual.revision();
        var batch = manual.tasks().logs().get(0);
        var due = Instant.parse(batch.runAt());
        byte[] pending = store.read();
        reopen();
        service.tick(due.minusMillis(1));
        assertThat(store.read()).isEqualTo(pending);
        service.tick(due);
        var finished = service.read(ADMIN);
        assertThat(finished.revision()).isEqualTo(version);
        assertThat(finished.tasks().logs().get(0).status()).isEqualTo("SUCCESS");
        var latest = service.change(ADMIN, version, "PUT", "branding", null, JSON.valueToTree(BRAND));
        reopen();
        service.tick(due);
        assertThat(service.read(ADMIN)).isEqualTo(latest);
        assertThat(latest.tasks().logs()).hasSize(1);
        assertThat(latest.tasks().logs().get(0).id()).isEqualTo(batch.id());
        assertThat(latest.tasks().logs().get(0).status()).isEqualTo("SUCCESS");
        reject(409, () -> change(ADMIN, "PUT", "tasks", job.id(),
                JSON.createObjectNode().put("action", "stop").put("logId", batch.id())));
    }

    @Test
    void appScopeSurvivesReopenWithoutPersistingOrReissuingThePlaintextKey() throws IOException {
        var committed = service.commit(ADMIN, 1, "POST", "applications", null, JSON.readTree("""
                {"name":"看板","enabled":true,"expiresAt":"%s","scopes":["status"],"dictionaryIds":[]}
                """.formatted(Instant.now().plusSeconds(900))));
        var pair = committed.issued();
        assertThat(new String(store.read(), StandardCharsets.UTF_8).contains(pair.secretKey())).isFalse();
        reopen();
        assertThat(service.open(pair.accessKey(), pair.secretKey(), null)).isEqualTo(java.util.Map.of("status", "UP"));
        String view = JSON.writeValueAsString(service.read(ADMIN));
        assertThat(view.contains(pair.secretKey()) || view.contains("secretDigest")).isFalse();
        addUsers();
        reject(403, () -> service.generate(FIRST, "unknown", false));
        assertThat(JSON.writeValueAsString(service.read(FIRST)).contains(pair.accessKey())).isFalse();
        reject(403, () -> service.open(pair.accessKey(), pair.secretKey(), "status"));
    }

    @Test
    void profileBelongsToCurrentAccountAndCannotFollowUserRecreation() throws IOException {
        addUsers();
        var profile = new SystemState.Profile("甲的昵称", "fixture@example.invalid", "+12345678", "green");
        var first = put(FIRST, "profile", profile);
        assertThat(first.profile()).isEqualTo(profile);
        assertThat(first.displayName()).isEqualTo("甲");
        for (UUID other : List.of(ADMIN, SECOND)) {
            assertThat(service.read(other).profile()).isEqualTo(SystemState.EMPTY_PROFILE);
            assertThat(JSON.writeValueAsString(service.read(other))).doesNotContain(profile.email(), profile.phone());
        }
        reject(404, () -> change(SECOND, "PUT", "profile", FIRST.toString(), JSON.valueToTree(profile)));
        reject(422, () -> put(FIRST, "profile", new SystemState.Profile("甲", "x..y@z.test", "", "blue")));
        reject(422, () -> put(FIRST, "profile", new SystemState.Profile("甲", "", "123", "blue")));
        reject(422, () -> put(FIRST, "profile", new SystemState.Profile("甲", "", "", "unknown")));
        reopen();
        assertThat(service.read(FIRST).profile()).isEqualTo(profile);

        String oldSession = service.monitor().login(FIRST.toString(), "甲");
        change(ADMIN, "DELETE", "users", FIRST.toString(), null);
        reject(403, () -> service.read(FIRST));
        add("users", user(FIRST, "新用户", ""));
        reject(401, () -> service.monitor().require(FIRST.toString(), oldSession));
        reopen();
        assertThat(service.read(FIRST).profile()).isEqualTo(SystemState.EMPTY_PROFILE);
        put(FIRST, "profile", profile);
        assertThat(change(FIRST, "DELETE", "profile", null, null).profile()).isEqualTo(SystemState.EMPTY_PROFILE);
    }

    @Test
    void siteEditorCanChangeBrandingButCannotReadOrChangeStorageAndLoginPolicies() {
        addUsers();
        add("roles", editor());
        grant(true, FIRST);
        assertThat(service.read(FIRST).writable()).containsExactly("settings");
        assertThat(service.read(FIRST).storage()).isNull();
        assertThat(service.read(FIRST).security()).isNull();
        reject(403, () -> put(SECOND, "branding", BRAND));
        reject(403, () -> put(FIRST, "storage", STORAGE));
        reject(403, () -> put(FIRST, "security", SECURITY));
        reject(403, () -> change(FIRST, "DELETE", "security", null, null));
        reject(403, () -> change(FIRST, "DELETE", "storage", null, null));
        put(FIRST, "branding", BRAND);
        assertThat(service.read(SECOND).branding()).isEqualTo(BRAND);
        put(ADMIN, "storage", STORAGE);
        assertThat(service.read(FIRST).files().uploadEnabled()).isFalse();
        assertThat(service.read(FIRST).files().quotaBytes()).isEqualTo(256 * 1024);
        reject(409, () -> change(FIRST, "POST", "files", null, upload("a.txt", "a")));
        var beforeRestart = put(ADMIN, "security", SECURITY);
        reopen();
        assertThat(service.read(ADMIN)).isEqualTo(beforeRestart);
        assertThat(beforeRestart.security()).isEqualTo(SECURITY);
        assertThat(beforeRestart.storage()).isEqualTo(STORAGE);
        assertThat(beforeRestart.branding()).isEqualTo(BRAND);
        change(FIRST, "DELETE", "branding", null, null);
        change(ADMIN, "DELETE", "storage", null, null);
        change(ADMIN, "DELETE", "security", null, null);
        reopen();
        var defaults = service.read(ADMIN);
        assertThat(defaults.branding()).isEqualTo(SystemState.DEFAULT_BRANDING);
        assertThat(defaults.storage()).isEqualTo(SystemState.DEFAULT_STORAGE);
        assertThat(defaults.security()).isEqualTo(SessionMonitor.Policy.defaults());
    }

    @Test
    void invalidConfigCannotChangePolicyOrExpireExistingSessions() {
        var monitor = service.monitor();
        String id = ADMIN.toString();
        String older = monitor.login(id, "虚构用户");
        String newer = monitor.login(id, "虚构用户");
        reject(422, () -> put(ADMIN, "branding", new SystemState.Branding("external", "green")));
        reject(422, () -> put(ADMIN, "branding", new SystemState.Branding("cube", "invalid")));
        reject(422, () -> put(ADMIN, "storage", new SystemState.Storage(true, 0, 100)));
        reject(422, () -> put(ADMIN, "storage", new SystemState.Storage(true, 64, 32)));
        reject(422, () -> put(ADMIN, "storage", new SystemState.Storage(true, 320, 513)));
        reject(422, () -> put(ADMIN, "security", new SessionMonitor.Policy(91, 90, 1, 4, 30)));
        monitor.require(id, older);
        monitor.require(id, newer);
        put(ADMIN, "security", SECURITY);
        reject(401, () -> monitor.require(id, older));
        monitor.require(id, newer);
    }

    @Test
    void batchImportsAreAtomicAndValidateAllReferencesBeforePublication() {
        var factory = department("factory", "");
        var team = department("team", "factory");
        var broken = department("broken", "unknown");
        reject(409, () -> batch("departments", factory, broken));
        assertThat(service.read(ADMIN).departments()).isEmpty();
        batch("departments", team, factory);
        var first = user(FIRST, "甲", "team");
        var second = user(SECOND, "乙", "factory");
        reject(409, () -> batch("users", first, first));
        reject(409, () -> batch("users", first, user(SECOND, "乙", "missing")));
        reject(422, () -> batch("users", first, second.deepCopy().put("admin", true)));
        reject(422, () -> batch("users"));
        reject(404, () -> batch("roles", editor()));
        assertThat(service.read(ADMIN).users()).isEmpty();
        batch("users", first, second);
        assertThat(service.read(ADMIN).revision()).isEqualTo(3);
        assertThat(service.read(FIRST).department()).isEqualTo("team");
        assertThat(service.read(SECOND).department()).isEqualTo("factory");
        reject(403, () -> change(FIRST, "POST", "imports", "departments", rows(broken)));
        reject(409, () -> batch("users", user(UUID.randomUUID(), "新增", "team"), first.deepCopy().put("name", "改名")));
        reopen();
        assertThat(service.read(ADMIN).users()).extracting(SystemState.User::name).containsExactly("甲", "乙");
    }

    @Test
    void bulkGrantsAndRemovalsNeverLeaveAValidPrefixApplied() {
        addUsers();
        add("roles", editor());
        reject(403, () -> change(FIRST, "POST", "grants", "editor", recipients(true, FIRST)));
        reject(422, () -> grant(true, FIRST, FIRST));
        reject(409, () -> grant(true, FIRST, UUID.randomUUID()));
        assertThat(service.read(FIRST).writable()).isEmpty();
        grant(true, FIRST, SECOND);
        grant(true, SECOND);
        assertThat(service.read(SECOND).grantedRoles()).containsExactly("站点维护");
        reject(409, () -> grant(false, FIRST, UUID.randomUUID()));
        reject(404, () -> change(ADMIN, "POST", "grants", "missing", recipients(true, SECOND)));
        reopen();
        assertThat(service.read(FIRST).writable()).containsExactly("settings");
        assertThat(service.read(SECOND).writable()).containsExactly("settings");
        grant(false, FIRST, SECOND);
        reopen();
        assertThat(service.read(FIRST).grantedRoles()).isEmpty();
        assertThat(service.read(SECOND).writable()).isEmpty();
        reject(403, () -> put(SECOND, "branding", BRAND));
    }

    @Test
    void largeEncodedFileSurvivesStorageRestartAndRemainsPrivate() throws IOException {
        addUsers();
        String text = "虚构记录0123456789\n".repeat(2200);
        byte[] source = text.getBytes(StandardCharsets.UTF_8);
        byte[] input = JSON.writeValueAsBytes(upload("fixture.txt", text));
        assertThat(text.length()).isGreaterThan(16_384);
        assertThatThrownBy(() -> ProtocolJson.read(new ByteArrayInputStream(input), input.length))
                .isInstanceOf(IOException.class);
        var upload = ProtocolJson.readWithFileContent(new ByteArrayInputStream(input), input.length);
        var files = change(FIRST, "POST", "files", null, upload).files();
        assertThat(files.usedBytes()).isEqualTo(source.length);
        assertThat(files.items()).hasSize(1);
        String id = files.items().get(0).id();
        put(ADMIN, "storage", new SystemState.Storage(true, 2, 8));
        reopen();
        var download = service.download(FIRST, id);
        assertThat(download.preview()).isEqualTo("text");
        assertThat(Arrays.equals(source, Base64.getDecoder().decode(download.content()))).isTrue();
        for (UUID other : List.of(SECOND, ADMIN)) {
            assertThat(service.read(other).files().items()).isEmpty();
            reject(404, () -> service.download(other, id));
        }
        reject(422, () -> change(FIRST, "POST", "files", null, upload("more.txt", "x")));
        reject(409, () -> change(ADMIN, "DELETE", "users", FIRST.toString(), null));
        change(ADMIN, "PUT", "users", FIRST.toString(), user(FIRST, "甲", "").put("enabled", false));
        reject(403, () -> service.download(FIRST, id));
    }

    private void addUsers() {
        batch("users", user(FIRST, "甲", ""), user(SECOND, "乙", ""));
    }

    private static ObjectNode upload(String name, String text) {
        return JSON.createObjectNode().put("name", name).put("folder", false).put("parentId", "")
                .put("content", Base64.getEncoder().encodeToString(text.getBytes(StandardCharsets.UTF_8)));
    }

    private static ObjectNode user(UUID id, String name, String department) {
        ObjectNode row = JSON.createObjectNode().put("id", id.toString()).put("name", name)
                .put("enabled", true).put("departmentId", department);
        row.putArray("roleIds");
        return row;
    }

    private static ObjectNode department(String id, String parent) {
        return JSON.createObjectNode().put("id", id).put("name", id).put("parentId", parent)
                .put("sort", 10).put("enabled", true);
    }

    private static ObjectNode editor() {
        ObjectNode row = JSON.createObjectNode().put("id", "editor").put("name", "站点维护").put("enabled", true);
        row.putArray("menuIds").add("settings");
        row.putArray("writeMenuIds").add("settings");
        return row;
    }

    private static ObjectNode rows(JsonNode... entries) {
        ObjectNode result = JSON.createObjectNode();
        result.putArray("rows").addAll(List.of(entries));
        return result;
    }

    private void batch(String section, JsonNode... entries) {
        change(ADMIN, "POST", "imports", section, rows(entries));
    }

    private static ObjectNode recipients(boolean assign, UUID... accounts) {
        ObjectNode result = JSON.createObjectNode().put("assign", assign);
        var ids = result.putArray("userIds");
        for (UUID account : accounts) {
            ids.add(account.toString());
        }
        return result;
    }

    private void grant(boolean assign, UUID... accounts) {
        change(ADMIN, "POST", "grants", "editor", recipients(assign, accounts));
    }

    private void add(String section, JsonNode entry) {
        change(ADMIN, "POST", section, null, entry);
    }

    private View put(UUID actor, String section, Object value) {
        return change(actor, "PUT", section, null, JSON.valueToTree(value));
    }

    private View change(UUID actor, String method, String section, String id, JsonNode input) {
        return service.change(actor, service.read(ADMIN).revision(), method, section, id, input);
    }

    /** 失败回执之外还核对内存版本与落盘字节，批量写入不能部分成功。 */
    private void reject(int expected, ThrowingCallable action) {
        int before = service.read(ADMIN).revision();
        byte[] bytes = store.read();
        assertThatThrownBy(action).isInstanceOfSatisfying(SystemFailure.class,
                failure -> assertThat(failure.status).isEqualTo(expected));
        assertThat(service.read(ADMIN).revision()).isEqualTo(before);
        assertThat(Arrays.equals(bytes, store.read())).isTrue();
    }
}
