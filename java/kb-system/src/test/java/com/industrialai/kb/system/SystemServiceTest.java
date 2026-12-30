package com.industrialai.kb.system;

import static java.nio.file.attribute.AclEntryFlag.DIRECTORY_INHERIT;
import static java.nio.file.attribute.AclEntryFlag.FILE_INHERIT;
import static java.nio.file.attribute.AclEntryType.ALLOW;
import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.attribute.AclEntry;
import java.nio.file.attribute.AclEntryPermission;
import java.nio.file.attribute.AclFileAttributeView;
import java.util.EnumSet;
import java.util.List;
import java.util.UUID;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.Executors;
import java.util.concurrent.TimeUnit;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.assertj.core.api.ThrowableAssert.ThrowingCallable;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;

/** 从真实私有文件恢复管理资料，覆盖跨集合参照、授权、版本竞争与提交失败。 */
class SystemServiceTest {

    private static final ObjectMapper JSON = new ObjectMapper();
    private static final UUID ADMIN = UUID.randomUUID();
    private static final UUID OTHER = UUID.randomUUID();
    private static final String CONFIG = """
            {"title":"车间知识库","copyright":"测试厂区","pageSize":20}
            """;
    private static final String ROLE = """
            {"id":"editor","name":"维护","enabled":true,"menuIds":["settings"],"writeMenuIds":["settings"]}
            """;
    private static final String FOLDER = """
            {"id":"base","name":"基础","enabled":true,"parentId":"","sort":10,"target":""}
            """;
    private static final String PAGE = """
            {"id":"settings","name":"配置","enabled":true,"parentId":"base","sort":5,"target":"settings"}
            """;
    private static final String DEPT = """
            {"id":"factory","name":"工厂","enabled":true,"parentId":"","sort":100}
            """;
    private static final String TEAM = """
            {"id":"team","name":"车间","enabled":true,"parentId":"factory","sort":10}
            """;
    private static final String USER = """
            {"id":"%s","name":"测试员","enabled":true,"departmentId":"team","roleIds":["editor"]}
            """.formatted(OTHER);

    @TempDir
    Path temporary;
    private LocalSystemStore store;
    private SystemService service;

    @BeforeEach
    void start() throws IOException {
        Path directory = Files.createDirectory(temporary.resolve("system"));
        var acl = Files.getFileAttributeView(directory, AclFileAttributeView.class);
        acl.setAcl(List.of(AclEntry.newBuilder().setPrincipal(acl.getOwner()).setType(ALLOW)
                .setPermissions(EnumSet.allOf(AclEntryPermission.class)).setFlags(FILE_INHERIT, DIRECTORY_INHERIT)
                .build()));
        store = new LocalSystemStore(directory, Files.writeString(directory.resolve("registry.json"), "fixture"));
        service = new SystemService(store, ADMIN);
    }

    @AfterEach
    void release() {
        if (store != null) {
            store.close();
        }
    }

    @Test
    void validatesHierarchyAndRevokesEveryAncestorAndRole() throws Exception {
        grant();
        var view = service.read(OTHER);
        assertThat(view.writable()).containsExactly("settings");
        assertThat(view.menus()).extracting(SystemState.Menu::id).containsExactly("settings", "base");
        assertThat(view.departments()).isEmpty();
        var result = service.change(OTHER, view.revision(), "PUT", "settings", null, JSON.readTree(CONFIG));
        assertThat(result.settings().pageSize()).isEqualTo(20);
        reject(409, () -> put("menus", "settings", PAGE.replace("\"target\":\"settings\"", "\"target\":\"dictionaries\"")));
        reject(409, () -> put("menus", "base", FOLDER.replace("\"parentId\":\"\"", "\"parentId\":\"settings\"")));
        put("menus", "base", FOLDER.replace("true", "false"));
        assertThat(service.read(OTHER).menus()).isEmpty();
        reject(403, () -> service.change(OTHER, result.revision(), "DELETE", "settings", null, null));
        put("menus", "base", FOLDER);
        put("roles", "editor", ROLE.replace("true", "false"));
        assertThat(service.read(OTHER).writable()).isEmpty();
        put("roles", "editor", ROLE);
        put("departments", "factory", DEPT.replace("true", "false"));
        reject(403, () -> service.read(OTHER));
        put("departments", "factory", DEPT);
        var restored = service.change(OTHER, revision(), "DELETE", "settings", null, null);
        assertThat(restored.settings()).isEqualTo(SystemState.DEFAULTS);
    }

    @Test
    void rejectsDanglingReferencesCyclesAndDuplicateIdsWithoutAdvancingRevision() throws Exception {
        grant();
        byte[] before = store.read();
        reject(409, () -> add("departments", TEAM));
        reject(409, () -> put("departments", "factory", DEPT.replace("\"parentId\":\"\"", "\"parentId\":\"team\"")));
        reject(409, () -> remove("departments", "factory"));
        reject(409, () -> remove("departments", "team"));
        reject(409, () -> remove("roles", "editor"));
        reject(409, () -> remove("menus", "settings"));
        reject(409, () -> add("users", USER.replace(OTHER.toString(), ADMIN.toString())));
        reject(422, () -> put("roles", "editor", ROLE.replace("settings", "users")));
        reject(422, () -> put("roles", "editor", ROLE.replace("\"editor\"", "\"other\"")));
        reject(404, () -> remove("users", ADMIN.toString()));
        assertThat(store.read()).isEqualTo(before);
        remove("users", OTHER.toString());
        reject(403, () -> service.read(OTHER));
        remove("roles", "editor");
        remove("menus", "settings");
        remove("menus", "base");
        remove("departments", "team");
        remove("departments", "factory");
        assertThat(service.read(ADMIN).departments()).isEmpty();
    }

    @ParameterizedTest
    @ValueSource(strings = {"\"20\"", "20.0", "20.9", "0", "11", "null", "true", "4294967316"})
    void refusesSettingsCoercion(String value) {
        reject(422, () -> put("settings", null, CONFIG.replace("20", value)));
        assertThat(revision()).isOne();
    }

    @Test
    void validatesDictionaryItemsAndPreventsArbitraryConfiguration() throws Exception {
        String item = "{\"label\":\"已处理\",\"value\":\"done\",\"sort\":1,\"enabled\":true}";
        String dictionary = "{\"id\":\"status\",\"name\":\"状态\",\"enabled\":true,\"items\":[%s]}";
        reject(409, () -> add("dictionaries", dictionary.formatted(item + "," + item)));
        for (String malformed : List.of(item.replace("done", "../"), item.replace("true", "\"true\""),
                item.replace("已处理", "已\\u0000处理"), item.replace("1", "-1"), "null")) {
            reject(422, () -> add("dictionaries", dictionary.formatted(malformed)));
        }
        reject(422, () -> put("settings", null, CONFIG.replace("{", "{\"url\":\"test\",")));
        add("dictionaries", dictionary.formatted(item));
        put("dictionaries", "status", dictionary.formatted(item).replace("true", "false"));
        reject(404, () -> service.options(ADMIN, "status"));
        put("dictionaries", "status", dictionary.formatted(item.replace("true", "false")));
        assertThat(service.options(ADMIN, "status").items()).isEmpty();
        assertThat(service.read(ADMIN).dictionaries().get(0).items().get(0).enabled()).isFalse();
        remove("dictionaries", "status");
        assertThat(revision()).isEqualTo(5);
    }

    @Test
    void competingWritesPublishExactlyOneRevision() throws Exception {
        var pool = Executors.newFixedThreadPool(2);
        var start = new CountDownLatch(1);
        try {
            var first = pool.submit(() -> attempt(start, JSON.readTree(CONFIG)));
            var second = pool.submit(() -> attempt(start, JSON.readTree(CONFIG.replace("20", "50"))));
            start.countDown();
            assertThat(List.of(first.get(5, TimeUnit.SECONDS), second.get(5, TimeUnit.SECONDS)))
                    .containsExactlyInAnyOrder(200, 412);
            assertThat(revision()).isEqualTo(2);
            assertThat(new SystemService(store, ADMIN).read(ADMIN)).isEqualTo(service.read(ADMIN));
        } finally {
            pool.shutdownNow();
        }
    }

    @Test
    void refusesCorruptionOwnerSwitchAndOutOfBandChanges() throws Exception {
        grant();
        assertThat(new SystemService(store, ADMIN).read(OTHER)).isEqualTo(service.read(OTHER));
        assertThatThrownBy(() -> new SystemService(store, OTHER)).isInstanceOf(IllegalStateException.class);
        byte[] broken = "{\"schema\":1,\"schema\":2}".getBytes(java.nio.charset.StandardCharsets.UTF_8);
        store.write(broken);
        assertThatThrownBy(() -> service.read(ADMIN)).isInstanceOf(IllegalStateException.class);
        assertThatThrownBy(() -> service.change(ADMIN, 7, "DELETE", "settings", null, null))
                .isInstanceOf(IllegalStateException.class);
        assertThatThrownBy(() -> new SystemService(store, ADMIN)).isInstanceOf(IllegalStateException.class);
        assertThat(store.read()).isEqualTo(broken);
    }

    @Test
    void failedDiskCommitLeavesMemoryAndDiskUnchanged() throws Exception {
        var snapshot = temporary.resolve("system/system-state.json");
        Files.setAttribute(snapshot, "dos:readonly", true);
        try {
            assertThatThrownBy(() -> put("settings", null, CONFIG)).isInstanceOf(IllegalStateException.class);
            assertThat(revision()).isOne();
            assertThat(new SystemService(store, ADMIN).read(ADMIN).settings()).isEqualTo(SystemState.DEFAULTS);
        } finally {
            Files.setAttribute(snapshot, "dos:readonly", false);
        }
        put("settings", null, CONFIG);
        assertThat(revision()).isEqualTo(2);
    }

    private int attempt(CountDownLatch start, JsonNode body) throws InterruptedException {
        start.await();
        try {
            service.change(ADMIN, 1, "PUT", "settings", null, body);
            return 200;
        } catch (SystemFailure failure) {
            return failure.status;
        }
    }

    private void grant() throws Exception {
        add("departments", DEPT);
        add("departments", TEAM);
        add("menus", FOLDER);
        put("menus", "settings", PAGE);
        add("roles", ROLE);
        add("users", USER);
    }

    private int revision() {
        return service.read(ADMIN).revision();
    }

    private void add(String section, String body) throws IOException {
        service.change(ADMIN, revision(), "POST", section, null, JSON.readTree(body));
    }

    private void put(String section, String id, String body) throws IOException {
        service.change(ADMIN, revision(), "PUT", section, id, JSON.readTree(body));
    }

    private void remove(String section, String id) {
        service.change(ADMIN, revision(), "DELETE", section, id, null);
    }

    private static void reject(int expected, ThrowingCallable action) {
        assertThatThrownBy(action).isInstanceOfSatisfying(SystemFailure.class,
                failure -> assertThat(failure.status).isEqualTo(expected));
    }
}
