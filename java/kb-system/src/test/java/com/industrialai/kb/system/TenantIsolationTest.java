package com.industrialai.kb.system;

import static java.nio.file.attribute.AclEntryFlag.DIRECTORY_INHERIT;
import static java.nio.file.attribute.AclEntryFlag.FILE_INHERIT;
import static java.nio.file.attribute.AclEntryType.ALLOW;
import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.attribute.AclEntry;
import java.nio.file.attribute.AclEntryPermission;
import java.nio.file.attribute.AclFileAttributeView;
import java.time.Clock;
import java.time.Instant;
import java.time.ZoneId;
import java.time.ZoneOffset;
import java.util.Arrays;
import java.util.Base64;
import java.util.EnumSet;
import java.util.List;
import java.util.UUID;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ObjectNode;
import com.industrialai.kb.system.ApplicationCenter.Issued;
import com.industrialai.kb.system.SystemPolicy.View;
import org.assertj.core.api.ThrowableAssert.ThrowingCallable;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;

/**
 * 在独占的 NTFS 存储中操作两个租户，时钟由测试精确推进。
 * 所有账号和文件都是虚构数据，断言不打印应用密钥或持久化原文。
 */
class TenantIsolationTest {
    private static final ObjectMapper JSON = new ObjectMapper();
    private static final Instant START = Instant.parse("2026-12-30T10:00:00Z");
    private static final UUID PLATFORM = UUID.randomUUID();
    private static final UUID EAST = UUID.randomUUID();
    private static final UUID WEST = UUID.randomUUID();
    private static final UUID MEMBER = UUID.randomUUID();
    private static final List<String> FEATURES = TenantCenter.FEATURES.stream().sorted().toList();
    private final TestClock clock = new TestClock();
    private Path registry;
    private LocalSystemStore store;
    private SystemService service;

    @BeforeEach
    void start(@TempDir Path temporary) throws IOException {
        Path directory = Files.createDirectory(temporary.resolve("private"));
        var acl = Files.getFileAttributeView(directory, AclFileAttributeView.class);
        acl.setAcl(List.of(AclEntry.newBuilder().setPrincipal(acl.getOwner()).setType(ALLOW)
                .setPermissions(EnumSet.allOf(AclEntryPermission.class)).setFlags(FILE_INHERIT, DIRECTORY_INHERIT)
                .build()));
        registry = Files.writeString(directory.resolve("registry.json"), "fixture");
        reopen();
        add(PLATFORM, "plans", plan("first", FEATURES));
        add(PLATFORM, "plans", plan("second", FEATURES));
        add(PLATFORM, "tenants", east());
        add(PLATFORM, "tenants", new TenantCenter.Tenant("west", "西区", WEST.toString(), "second",
                "", "", START.plusSeconds(3600).toString(), true));
    }

    @Test
    void objectStoreProfilesAreIsolatedAndNeverActivateStorage() {
        var config = new ObjectStoreProfile("https://s3.example.com", "cn-test-1", "data-store", "qa/docs",
                "KB_S3_TEST_ID", "KB_S3_TEST_SECRET", false);
        var saved = put(EAST, "objectStore", null, config);
        assertThat(saved.objectStore()).isEqualTo(config);
        assertThat(saved.storage()).isEqualTo(SystemState.DEFAULT_STORAGE);
        assertThat(service.read(WEST).objectStore()).isNull();
        assertThat(service.read(PLATFORM).objectStore()).isNull();
        reopen();
        assertThat(service.read(EAST).objectStore()).isEqualTo(config);
        for (String key : List.of("endpoint", "region", "bucket", "prefix", "accessKeyRef", "secretRef", "password")) {
            ObjectNode invalid = JSON.valueToTree(config);
            invalid.put(key, "../invalid");
            reject(422, () -> put(EAST, "objectStore", null, invalid));
        }
        put(PLATFORM, "plans", "first", plan("first", List.of("settings")));
        assertThat(service.read(EAST).objectStore()).isNull();
        reject(403, () -> change(EAST, "DELETE", "objectStore", null, null));
        put(PLATFORM, "plans", "first", plan("first", FEATURES));
        assertThat(change(EAST, "DELETE", "objectStore", null, null).objectStore()).isNull();
    }

    @Test
    void versionFourUpgradeHandlesTheEntireDirectoryAtomically() throws IOException {
        ObjectNode legacy = (ObjectNode) JSON.readTree(store.read());
        var fields = List.of("accounts", "images", "roleAccess", "smsLogs", "objectStores");
        legacy.put("schema", 4).remove(fields);
        for (var child : legacy.at("/tenancy/spaces")) {
            ((ObjectNode) child).put("schema", 4).remove(fields);
        }
        for (var key : fields) {
            var forged = legacy.deepCopy();
            ((ObjectNode) forged.at("/tenancy/spaces/east")).putObject(key);
            assertThatThrownBy(() -> SystemChanges.upgrade(forged, PLATFORM.toString())).isInstanceOf(SystemFailure.class);
        }
        byte[] original = JSON.writeValueAsBytes(legacy);
        store.write(original);
        reopen();
        assertThat(service.read(EAST).tenant().id()).isEqualTo("east");
        assertThat(service.read(WEST).tenant().id()).isEqualTo("west");
        assertThat(store.read()).isEqualTo(original);
        put(EAST, "storage", null, SystemState.DEFAULT_STORAGE);
        var disk = JSON.readTree(store.read());
        assertThat(disk.path("schema").asInt()).isEqualTo(SystemState.SCHEMA);
        for (var child : disk.at("/tenancy/spaces")) {
            assertThat(child.path("schema").asInt()).isEqualTo(SystemState.SCHEMA);
            assertThat(child.path("accounts").path("entries").isEmpty()).isTrue();
        }
        reopen();
        assertThat(service.read(WEST).account().configured()).isFalse();
    }

    @Test
    void versionFiveKeepsPasswordsWithoutSilentlyEnablingAccountLogin() throws IOException {
        String password = UUID.randomUUID() + "A9";
        put(EAST, "password", null, new AccountGuard.Password("", password));
        var previous = (ObjectNode) JSON.readTree(store.read());
        for (String path : List.of("", "/tenancy/spaces/east", "/tenancy/spaces/west")) {
            var space = (ObjectNode) previous.at(path);
            space.put("schema", 5);
            ((ObjectNode) space.path("accounts")).remove("usernames");
        }
        var forged = previous.deepCopy();
        ((ObjectNode) forged.at("/tenancy/spaces/east/accounts")).putObject("usernames")
                .put(EAST.toString(), "admin");
        assertThatThrownBy(() -> SystemChanges.upgrade(forged, PLATFORM.toString())).isInstanceOf(SystemFailure.class);
        store.write(JSON.writeValueAsBytes(previous));
        reopen();
        assertThat(service.read(EAST).account().configured()).isTrue();
        assertThat(service.read(EAST).account().username()).isEmpty();
        assertThat(service.read(WEST).account().configured()).isFalse();
        assertThat(JSON.readTree(store.read()).equals(previous)).isTrue();
        var update = JSON.createObjectNode().put("username", "admin").put("current", password)
                .put("replacement", UUID.randomUUID() + "Z8");
        put(EAST, "password", null, update);
        reopen();
        assertThat(service.read(EAST).account().username()).isEqualTo("admin");
        assertThat(service.read(PLATFORM).account().username()).isEmpty();
        assertThat(JSON.readTree(store.read()).at("/tenancy/spaces/west/accounts/usernames").isObject()).isTrue();
    }

    private void reopen() {
        release();
        store = new LocalSystemStore(registry.getParent(), registry);
        service = new SystemService(store, PLATFORM, clock);
    }

    @AfterEach
    void release() {
        if (store != null) {
            store.close();
        }
    }

    @Test
    void identicalCodesAndFilenamesResolveOnlyInCurrentSpaceAcrossRestart() throws IOException {
        add(EAST, "dictionaries", dictionary("东区状态"));
        add(WEST, "dictionaries", dictionary("西区状态"));
        put(EAST, "storage", null, new SystemState.Storage(true, 1, 1));
        String file = add(EAST, "files", upload("a".repeat(1024))).files().items().get(0).id();
        reject(422, () -> add(EAST, "files", upload("z").put("name", "extra.txt")));
        add(WEST, "files", upload("b".repeat(1025)));
        reopen();
        assertThat(service.read(EAST).tenant().id()).isEqualTo("east");
        assertThat(service.read(WEST).tenancy()).isNull();
        assertThat(service.read(PLATFORM).tenant()).isNull();
        assertThat(service.options(EAST, "status").items().get(0).label()).isEqualTo("东区状态");
        assertThat(service.options(WEST, "status").items().get(0).label()).isEqualTo("西区状态");
        assertThat(service.read(EAST).files().usedBytes()).isEqualTo(1024);
        assertThat(service.read(WEST).files().usedBytes()).isEqualTo(1025);
        assertThat(service.download(EAST, file).name()).isEqualTo("private.txt");
        assertThat(JSON.writeValueAsString(service.read(PLATFORM))).doesNotContain("东区状态", "西区状态", file);
        reject(404, () -> service.download(WEST, file));
        reject(404, () -> service.download(PLATFORM, file));
        reject(404, () -> service.options(PLATFORM, "status"));
    }

    @Test
    void seatLimitsCoverImportsAndDisabledMembersWithoutConsumingOtherTenantSeats() {
        int platformVersion = service.read(PLATFORM).revision();
        int westVersion = service.read(WEST).revision();
        var batch = JSON.createObjectNode();
        batch.putArray("rows").add(user(MEMBER)).add(user(UUID.randomUUID()));
        reject(409, () -> change(EAST, "POST", "imports", "users", batch));
        assertThat(service.read(EAST).users()).isEmpty();
        add(EAST, "users", user(MEMBER).put("enabled", false));
        assertThat(service.read(PLATFORM).revision()).isEqualTo(platformVersion + 1);
        assertThat(service.read(WEST).revision()).isEqualTo(westVersion);
        reject(409, () -> add(EAST, "users", user(UUID.randomUUID())));
        reject(409, () -> put(PLATFORM, "plans", "first", plan("first", FEATURES).put("maxUsers", 1)));
        add(WEST, "users", user(UUID.randomUUID()));
        reopen();
        assertThat(service.read(PLATFORM).tenancy().tenants()).allMatch(tenant -> tenant.members() == 2);
        assertThat(service.read(EAST).users()).extracting(SystemState.User::id).containsExactly(MEMBER.toString());
    }

    @Test
    void accountsCannotClaimASecondWorkspaceOrManageSubtenants() {
        reject(403, () -> add(EAST, "plans", plan("nested", FEATURES)));
        reject(403, () -> add(EAST, "tenants", east()));
        reject(409, () -> add(EAST, "users", user(PLATFORM)));
        reject(409, () -> add(EAST, "users", user(WEST)));
        reject(409, () -> add(PLATFORM, "users", user(EAST)));
        add(EAST, "users", user(MEMBER));
        reject(409, () -> add(WEST, "users", user(MEMBER)));
        reject(409, () -> add(PLATFORM, "users", user(MEMBER)));
        assertThat(service.read(MEMBER).tenant().id()).isEqualTo("east");
        assertThat(service.read(MEMBER).admin()).isFalse();
        assertThat(service.read(MEMBER).tenancy()).isNull();
    }

    @Test
    void packageReductionLimitsRoleGrantsDirectRoutesAndPendingEdits() {
        add(EAST, "roles", new SystemState.Role("editor", "编辑", List.of("dictionaries"), List.of("dictionaries"), true));
        var member = user(MEMBER);
        member.withArray("roleIds").add("editor");
        add(EAST, "users", member);
        add(MEMBER, "dictionaries", dictionary("测试值"));
        var file = add(MEMBER, "files", upload("abc")).files().items().get(0).id();
        var oldVersion = service.read(EAST).revision();
        var unchanged = service.read(WEST).revision();
        assertThat(service.options(MEMBER, "status").items()).hasSize(1);
        put(PLATFORM, "plans", "first", plan("first", List.of("settings")));
        assertThat(service.read(EAST).revision()).isEqualTo(oldVersion + 1);
        assertThat(service.read(WEST).revision()).isEqualTo(unchanged);
        assertThat(service.read(MEMBER).menus()).isEmpty();
        assertThat(service.read(MEMBER).writable()).isEmpty();
        assertThat(service.read(EAST).users()).isEmpty();
        assertThat(service.read(EAST).dictionaries()).isEmpty();
        assertThat(service.read(EAST).files()).isNull();
        assertThat(service.read(EAST).channels()).isNull();
        reject(403, () -> add(MEMBER, "dictionaries", dictionary("新数据")));
        reject(403, () -> service.options(EAST, "status"));
        reject(403, () -> service.options(MEMBER, "status"));
        reject(403, () -> service.download(MEMBER, file));
        reject(403, () -> service.generate(EAST, "unknown", true));
        reject(403, () -> change(EAST, "POST", "imports", "users", JSON.createObjectNode()));
        reject(403, () -> put(EAST, "storage", null, SystemState.DEFAULT_STORAGE));
        reject(412, () -> service.change(EAST, oldVersion, "PUT", "settings", null, JSON.valueToTree(SystemState.DEFAULTS)));
        reopen();
        reject(403, () -> service.options(MEMBER, "status"));
        put(PLATFORM, "plans", "first", plan("first", FEATURES));
        assertThat(service.options(MEMBER, "status").items()).hasSize(1);
        assertThat(service.download(MEMBER, file).name()).isEqualTo("private.txt");
    }

    @Test
    void applicationKeysAndTaskExecutionUseTheOwningTenantAndCurrentFeatures() throws IOException {
        add(EAST, "dictionaries", dictionary("东区"));
        add(WEST, "dictionaries", dictionary("西区"));
        Issued eastApp = application(EAST);
        Issued westApp = application(WEST);
        assertThat(JSON.writeValueAsString(options(eastApp))).contains("东区").doesNotContain("西区");
        assertThat(JSON.writeValueAsString(options(westApp))).contains("西区").doesNotContain("东区");
        assertThat(JSON.writeValueAsString(service.read(PLATFORM)).contains(eastApp.accessKey())).isFalse();
        queue(EAST);
        queue(WEST);
        put(PLATFORM, "plans", "first", plan("first", List.of("applications")));
        reject(403, () -> options(eastApp));
        service.open(eastApp.accessKey(), eastApp.secretKey(), null);
        put(PLATFORM, "plans", "first", plan("first", List.of("dictionaries")));
        reject(401, () -> service.open(eastApp.accessKey(), eastApp.secretKey(), null));
        reject(403, () -> add(EAST, "tasks", JSON.createObjectNode()));
        assertThat(service.read(EAST).tasks()).isNull();
        reopen();
        clock.time = START.plusSeconds(9);
        service.tick(clock.instant());
        assertThat(service.read(WEST).tasks().logs().get(0).status()).isEqualTo("SUCCESS");
        assertThat(service.read(PLATFORM).tasks().logs()).isEmpty();
        assertThat(JSON.writeValueAsString(options(westApp))).contains("西区");
        put(PLATFORM, "plans", "first", plan("first", FEATURES));
        assertThat(service.read(EAST).tasks().logs().get(0).status()).isEqualTo("PENDING");
        assertThat(JSON.writeValueAsString(options(eastApp))).contains("东区");
        service.tick(clock.instant());
        assertThat(service.read(EAST).tasks().logs().get(0).status()).isEqualTo("SUCCESS");
    }

    @Test
    void expiryAndRenewalNeverReviveExistingSessionsEvenWithoutAnIntermediateRequest() {
        add(EAST, "users", user(MEMBER));
        String east = login(EAST);
        String member = login(MEMBER);
        String west = login(WEST);
        clock.time = START.plusSeconds(60).minusNanos(1);
        assertThat(service.accessible(EAST)).isTrue();
        clock.time = START.plusSeconds(60);
        assertThat(service.accessible(EAST)).isFalse();
        reject(403, () -> service.read(EAST));
        put(PLATFORM, "tenants", "east", east().put("expiresAt", START.plusSeconds(120).toString()));
        reject(401, () -> require(EAST, east));
        reject(401, () -> require(MEMBER, member));
        String renewed = login(EAST);
        clock.time = START.plusSeconds(120);
        put(PLATFORM, "tenants", "east", east().put("expiresAt", START.plusSeconds(180).toString()));
        reject(401, () -> require(EAST, renewed));
        require(WEST, west);
    }

    @Test
    void disablingTenantOrPlanInvalidatesAllItsSessionsAndPausesJobsAndApps() {
        add(EAST, "dictionaries", dictionary("东区"));
        Issued app = application(EAST);
        queue(EAST);
        String east = login(EAST);
        String west = login(WEST);
        service.monitor(EAST).track(EAST.toString(), "GET", "snapshot", "OK", uuid(), 1);
        var first = service.monitor(EAST).view(east);
        assertThat(first.logs()).hasSize(1);
        assertThat(service.monitor(WEST).view(west).logs()).isEmpty();
        reject(404, () -> service.monitor(WEST).kick(first.sessions().get(0).publicId(), west));
        put(PLATFORM, "tenants", "east", east().put("enabled", false));
        reject(403, () -> service.read(EAST));
        reject(401, () -> options(app));
        clock.time = START.plusSeconds(10);
        service.tick(clock.instant());
        put(PLATFORM, "tenants", "east", east());
        reject(401, () -> require(EAST, east));
        String fresh = login(EAST);
        put(PLATFORM, "plans", "first", plan("first", FEATURES).put("enabled", false));
        reject(401, () -> options(app));
        reject(403, () -> service.read(EAST));
        service.tick(clock.instant());
        put(PLATFORM, "plans", "first", plan("first", FEATURES));
        reject(401, () -> require(EAST, fresh));
        require(WEST, west);
        assertThat(service.read(EAST).tasks().logs().get(0).status()).isEqualTo("PENDING");
        options(app);
    }

    @Test
    void reopeningRejectsNestedSnapshotsAndReassignedMembersWithoutRewritingDisk() throws IOException {
        add(EAST, "users", user(MEMBER));
        byte[] valid = store.read();
        ObjectNode nested = (ObjectNode) JSON.readTree(valid);
        ((ObjectNode) nested.at("/tenancy/spaces/east")).set("tenancy", nested.get("tenancy").deepCopy());
        ObjectNode duplicate = (ObjectNode) JSON.readTree(valid);
        ((ObjectNode) duplicate.at("/tenancy/spaces/west")).withArray("users").add(user(MEMBER));
        for (var forged : List.of(nested, duplicate)) {
            byte[] bytes = JSON.writeValueAsBytes(forged);
            store.write(bytes);
            assertThatThrownBy(() -> new SystemService(store, PLATFORM, clock)).isInstanceOf(IllegalStateException.class);
            assertThat(Arrays.equals(bytes, store.read())).isTrue();
        }
        store.write(valid);
        reopen();
        assertThat(service.read(MEMBER).tenant().id()).isEqualTo("east");
    }

    private static String uuid() {
        return UUID.randomUUID().toString();
    }

    private String login(UUID actor) {
        return service.monitor(actor).login(actor.toString(), service.read(actor).displayName());
    }

    private void require(UUID actor, String secret) {
        service.monitor(actor).require(actor.toString(), secret);
    }

    private Issued application(UUID actor) {
        var form = JSON.createObjectNode().put("name", "看板").put("enabled", true)
                .put("expiresAt", START.plusSeconds(3600).toString());
        form.putArray("scopes").add("status").add("dictionaries");
        form.putArray("dictionaryIds").add("status");
        return service.commit(actor, service.read(actor).revision(), "POST", "applications", null, form).issued();
    }

    private Object options(Issued app) {
        return service.open(app.accessKey(), app.secretKey(), "status");
    }

    private void queue(UUID actor) {
        var form = JSON.createObjectNode().put("name", "统计").put("handler", "inventory")
                .put("schedule", "fixed").put("expression", "600").put("enabled", true);
        String id = add(actor, "tasks", form).tasks().jobs().get(0).id();
        put(actor, "tasks", id, JSON.createObjectNode().put("action", "run"));
    }

    private static ObjectNode plan(String id, List<String> features) {
        return JSON.valueToTree(new TenantCenter.Plan(id, id, features, 2, true, ""));
    }

    private static ObjectNode east() {
        return JSON.valueToTree(new TenantCenter.Tenant("east", "东区", EAST.toString(), "first",
                "", "", START.plusSeconds(60).toString(), true));
    }

    private static ObjectNode upload(String text) {
        return JSON.createObjectNode().put("parentId", "").put("folder", false).put("name", "private.txt")
                .put("content", Base64.getEncoder().encodeToString(text.getBytes(StandardCharsets.UTF_8)));
    }

    private static ObjectNode user(UUID id) {
        return JSON.valueToTree(new SystemState.User(id.toString(), "普通成员", "", List.of(), true));
    }

    private static SystemState.Dictionary dictionary(String label) {
        var option = new SystemState.Item(label, "active", 1, true, "green");
        return new SystemState.Dictionary("status", "状态", true, List.of(option));
    }

    private View add(UUID actor, String section, Object input) {
        return change(actor, "POST", section, null, JSON.valueToTree(input));
    }

    private View put(UUID actor, String section, String id, Object input) {
        return change(actor, "PUT", section, id, JSON.valueToTree(input));
    }

    private View change(UUID actor, String method, String section, String id, JsonNode input) {
        return service.change(actor, service.read(actor).revision(), method, section, id, input);
    }

    private void reject(int status, ThrowingCallable action) {
        byte[] bytes = store.read();
        assertThatThrownBy(action).isInstanceOfSatisfying(SystemFailure.class,
                failure -> assertThat(failure.status).isEqualTo(status));
        assertThat(Arrays.equals(bytes, store.read())).isTrue();
    }

    private static final class TestClock extends Clock {
        Instant time = START;

        @Override
        public ZoneId getZone() {
            return ZoneOffset.UTC;
        }

        @Override
        public Clock withZone(ZoneId zone) {
            return Clock.fixed(time, zone);
        }

        @Override
        public Instant instant() {
            return time;
        }
    }
}
