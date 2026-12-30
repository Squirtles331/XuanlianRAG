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
import java.time.Instant;
import java.util.EnumSet;
import java.util.List;
import java.util.UUID;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ObjectNode;
import com.industrialai.kb.system.SystemPolicy.View;
import com.industrialai.kb.system.SystemState.Department;
import com.industrialai.kb.system.SystemState.Dictionary;
import com.industrialai.kb.system.SystemState.Role;
import com.industrialai.kb.system.SystemState.User;
import org.assertj.core.api.ThrowableAssert.ThrowingCallable;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;

/**
 * 在独立本机空间交叉验证页面授权、用户与部门数据范围和写入动作。
 * 即使客户端隐藏了按钮，直接提交操作也必须按当前快照检查权限。
 */
class RoleAccessTest {
    private static final ObjectMapper JSON = new ObjectMapper();
    private static final UUID OWNER = UUID.randomUUID();
    private static final UUID SELF = UUID.randomUUID();
    private static final List<String> DIRECTORY = List.of("users", "departments");
    private static final List<String> EDITORS = List.of("dictionaries", "settings");
    private static final Dictionary DICTIONARY = new Dictionary("status", "设备状态", true, List.of());
    private Path registry;
    private LocalSystemStore store;
    private SystemService service;

    @BeforeEach
    void start(@TempDir Path temporary) throws IOException {
        Path dir = Files.createDirectory(temporary.resolve("private"));
        var acl = Files.getFileAttributeView(dir, AclFileAttributeView.class);
        acl.setAcl(List.of(AclEntry.newBuilder().setPrincipal(acl.getOwner()).setType(ALLOW)
                .setPermissions(EnumSet.allOf(AclEntryPermission.class)).setFlags(FILE_INHERIT, DIRECTORY_INHERIT)
                .build()));
        registry = Files.writeString(dir.resolve("registry.json"), "fixture");
        open();
    }

    private void open() {
        store = new LocalSystemStore(registry.getParent(), registry);
        service = new SystemService(store, OWNER);
    }

    @AfterEach
    void close() {
        if (store != null) {
            store.close();
            store = null;
        }
    }

    @Test
    void selfDepartmentTreeAndAllFollowTheCurrentRoleWithoutIncludingHiddenParents() {
        hierarchy();
        ObjectNode readers = readers("directory", DIRECTORY, "SELF");
        add("roles", readers);
        member("line", "directory");
        assertScope(List.of("本人"), List.of("line"));
        update(readers("directory", DIRECTORY, "DEPARTMENT"));
        assertScope(List.of("本人", "同组"), List.of("line"));
        update(readers("directory", DIRECTORY, "TREE"));
        assertScope(List.of("本人", "同组", "工段", "工位"), List.of("line", "area", "station"));
        assertThat(service.read(SELF).departments()).extracting(Department::parentId).containsExactly("", "line", "area");
        update(readers("directory", DIRECTORY, "ALL"));
        assertThat(service.read(SELF).users()).hasSize(6);
        assertThat(service.read(SELF).departments()).hasSize(5);
        assertThat(service.read(SELF).users()).allMatch(user -> user.roleIds().isEmpty());
        assertThat(service.read(SELF).roleAccess()).isEmpty();
        assertThat(service.read(OWNER).roleAccess()).containsKey("directory");
    }

    @Test
    void customScopeIsExactAndKeepsUnselectedSelfAndDescendantsOutOfResults() {
        hierarchy();
        add("roles", readers("directory", DIRECTORY, "CUSTOM", "area", "yard"));
        member("line", "directory");
        assertScope(List.of("工段", "外组"), List.of("area", "yard"));
        assertThat(service.read(SELF).departments()).allMatch(department -> department.parentId().isEmpty());
        assertThat(service.read(SELF).users()).extracting(User::departmentId).containsExactlyInAnyOrder("area", "yard");
        close();
        open();
        assertScope(List.of("工段", "外组"), List.of("area", "yard"));
    }

    @Test
    void onlyRolesGrantingTheSamePageContributeToItsUnion() {
        hierarchy();
        add("roles", readers("local", List.of("users"), "DEPARTMENT"));
        add("roles", readers("remote", List.of("users"), "CUSTOM", "station"));
        add("roles", readers("other", List.of("departments"), "CUSTOM", "yard"));
        add("roles", readers("site", List.of("settings"), "ALL"));
        member("line", "local", "remote", "other", "site");
        assertScope(List.of("本人", "同组", "工位"), List.of("yard"));
        assertThat(service.read(SELF).users()).allMatch(user -> user.departmentId().isEmpty() && user.roleIds().isEmpty());
        update(readers("remote", List.of("users"), "CUSTOM", "station").put("enabled", false));
        assertScope(List.of("本人", "同组"), List.of("yard"));
        change(OWNER, "PUT", "menus", "users", new SystemState.Menu("users", "用户管理", "", 10, false, "users"));
        assertScope(List.of(), List.of("yard"));
    }

    @Test
    void missingDepartmentCannotExposeOtherUnassignedUsers() {
        add("roles", readers("directory", DIRECTORY, "DEPARTMENT"));
        add("users", user("未分配", ""));
        member("", "directory");
        assertScope(List.of("本人"), List.of());
        update(readers("directory", DIRECTORY, "TREE"));
        assertScope(List.of("本人"), List.of());
    }

    @Test
    void dictionaryActionsAreIndependentAndRevocationTakesPrecedenceOverStaleRevision() {
        add("roles", editor("writer", "dictionaries.create"));
        member("", "writer");
        change(SELF, "POST", "dictionaries", null, DICTIONARY);
        int oldVersion = service.read(SELF).revision();
        rejects(403, () -> change(SELF, "PUT", "dictionaries", "status", DICTIONARY));
        rejects(403, () -> change(SELF, "DELETE", "dictionaries", "status", null));
        update(editor("writer", "dictionaries.edit"));
        rejects(403, () -> service.change(SELF, oldVersion, "POST", "dictionaries", null, JSON.valueToTree(DICTIONARY)));
        change(SELF, "PUT", "dictionaries", "status", new Dictionary("status", "已更新", true, List.of()));
        assertThat(service.read(OWNER).dictionaries().get(0).name()).isEqualTo("已更新");
        rejects(403, () -> change(SELF, "DELETE", "dictionaries", "status", null));
        update(editor("writer", "dictionaries.delete"));
        change(SELF, "DELETE", "dictionaries", "status", null);
        update(editor("writer"));
        assertThat(service.read(SELF).actions()).isEmpty();
        assertThat(service.read(SELF).writable()).isEmpty();
        rejects(403, () -> change(SELF, "POST", "dictionaries", null, DICTIONARY));
    }

    @Test
    void savingSiteSettingsAndRestoringBrandImagesAreDistinctOperations() {
        add("roles", editor("writer", "settings.edit", "branding.reset"));
        member("", "writer");
        change(SELF, "PUT", "settings", null, new SystemState.Settings("车间资料", "", 20));
        rejects(403, () -> change(SELF, "DELETE", "settings", null, null));
        rejects(403, () -> change(SELF, "PUT", "branding", null, SystemState.DEFAULT_BRANDING));
        rejects(403, () -> change(SELF, "PUT", "brandImages", "logo", JSON.createObjectNode()));
        change(SELF, "DELETE", "branding", null, null);
        change(SELF, "DELETE", "brandImages", "logo", null);
        update(editor("writer", "settings.reset", "branding.edit"));
        rejects(403, () -> change(SELF, "PUT", "settings", null, SystemState.DEFAULTS));
        change(SELF, "DELETE", "settings", null, null);
        assertThat(service.read(SELF).settings()).isEqualTo(SystemState.DEFAULTS);
        change(SELF, "PUT", "branding", null, new SystemState.Branding("cube", "green"));
        rejects(403, () -> change(SELF, "DELETE", "branding", null, null));
        rejects(403, () -> change(SELF, "DELETE", "brandImages", "favicon", null));
        assertThat(service.read(OWNER).branding().theme()).isEqualTo("green");
    }

    @Test
    void roleActionsRequireWriteAccessToTheMatchingMenu() {
        var first = editor("writer", "settings.edit", "dictionaries.create");
        first.putArray("writeMenuIds").add("dictionaries");
        add("roles", first);
        var second = editor("reviewer", "branding.edit", "dictionaries.delete");
        second.putArray("writeMenuIds").add("settings");
        add("roles", second);
        member("", "writer", "reviewer");
        assertThat(service.read(SELF).actions()).containsExactly("dictionaries.create", "branding.edit");
        rejects(403, () -> change(SELF, "PUT", "settings", null, SystemState.DEFAULTS));
        update(first.put("enabled", false));
        assertThat(service.read(SELF).actions()).containsExactly("branding.edit");
        rejects(403, () -> change(SELF, "POST", "dictionaries", null, DICTIONARY));
        change(OWNER, "PUT", "menus", "settings", new SystemState.Menu("settings", "系统配置", "", 60, false, "settings"));
        assertThat(service.read(SELF).actions()).isEmpty();
        rejects(403, () -> change(SELF, "PUT", "branding", null, SystemState.DEFAULT_BRANDING));
    }

    @Test
    void tenantFeaturesBoundRoleAndAdministratorGrants() throws IOException {
        add("roles", editor("writer", "dictionaries.create", "branding.reset"));
        member("", "writer");
        var state = JSON.readValue(store.read(), SystemState.class);
        var policy = new SystemPolicy(state, OWNER.toString());
        var scope = new SystemPolicy.TenantScope("line", "生产线", "只读资料", "2032-01-01T00:00:00Z", 4, 2,
                List.of("dictionaries"));
        View member = policy.view(SELF.toString(), scope, Instant.EPOCH);
        View owner = policy.view(OWNER.toString(), scope, Instant.EPOCH);
        assertThat(member.actions()).containsExactly("dictionaries.create");
        assertThat(owner.actions()).containsExactly("dictionaries.create", "dictionaries.edit", "dictionaries.delete");
        assertThat(owner.users()).isEmpty();
        assertThat(owner.roleAccess()).isEmpty();
        rejects(403, () -> SystemChanges.authorize(owner, "brandImages"));
        rejects(403, () -> SystemChanges.authorize(member, "branding"));
    }

    @Test
    void invalidRulesAndDanglingReferencesNeverChangeTheCurrentSnapshot() {
        add("departments", new Department("line", "生产线", "", 10, true));
        int before = service.read(OWNER).revision();
        rejects(422, () -> add("roles", readers("directory", DIRECTORY, "INVALID")));
        rejects(422, () -> add("roles", readers("directory", DIRECTORY, "SELF", "line")));
        rejects(422, () -> add("roles", readers("directory", DIRECTORY, "CUSTOM")));
        rejects(422, () -> add("roles", readers("directory", DIRECTORY, "CUSTOM", "line", "line")));
        rejects(422, () -> add("roles", editor("writer", "users.delete")));
        rejects(422, () -> add("roles", editor("writer", "settings.edit", "settings.edit")));
        rejects(409, () -> add("roles", readers("directory", DIRECTORY, "CUSTOM", "missing")));
        assertThat(service.read(OWNER).revision()).isEqualTo(before);
        add("roles", readers("directory", DIRECTORY, "CUSTOM", "line"));
        rejects(409, () -> change(OWNER, "DELETE", "departments", "line", null));
        change(OWNER, "DELETE", "roles", "directory", null);
        assertThat(service.read(OWNER).roleAccess()).isEmpty();
        change(OWNER, "DELETE", "departments", "line", null);
    }

    @Test
    void versionFourKeepsLegacyAccessAndPartialUpdatesDoNotResetRestrictions() throws IOException {
        Role role = new Role("writer", "字典维护", List.of("users", "dictionaries"), List.of("dictionaries"), true);
        add("roles", role);
        member("", "writer");
        add("users", user("未分配", ""));
        ObjectNode snapshot = (ObjectNode) JSON.readTree(store.read());
        close();
        snapshot.put("schema", 4).remove(List.of("roleAccess", "images", "smsLogs", "accounts", "objectStores"));
        Path path = registry.resolveSibling("system-state.json");
        Files.write(path, JSON.writeValueAsBytes(snapshot));
        open();
        assertThat(service.read(SELF).users()).hasSize(2);
        assertThat(service.read(SELF).actions()).containsExactly("dictionaries.create", "dictionaries.edit", "dictionaries.delete");
        assertThat(JSON.readTree(Files.readAllBytes(path)).path("schema").intValue()).isEqualTo(4);
        ObjectNode restricted = JSON.valueToTree(role);
        restricted.set("access", JSON.valueToTree(new RoleAccess.Rule("SELF", List.of(), List.of("dictionaries.edit"))));
        update(restricted);
        change(OWNER, "PUT", "roles", role.id(), role);
        assertThat(service.read(SELF).users()).extracting(User::id).containsExactly(SELF.toString());
        assertThat(service.read(SELF).actions()).containsExactly("dictionaries.edit");
        assertThat(JSON.readTree(Files.readAllBytes(path)).path("schema").intValue()).isEqualTo(SystemState.SCHEMA);
    }

    private void hierarchy() {
        add("departments", new Department("site", "厂区", "", 10, true));
        add("departments", new Department("line", "生产线", "site", 20, true));
        add("departments", new Department("area", "工段", "line", 30, true));
        add("departments", new Department("station", "工位", "area", 40, true));
        add("departments", new Department("yard", "外组", "site", 50, true));
        add("users", user("同组", "line"));
        add("users", user("工段", "area"));
        add("users", user("工位", "station"));
        add("users", user("外组", "yard"));
        add("users", user("未分配", ""));
    }

    private void assertScope(List<String> users, List<String> departments) {
        var view = service.read(SELF);
        assertThat(view.users()).extracting(User::name).containsExactlyInAnyOrderElementsOf(users);
        assertThat(view.departments()).extracting(Department::id).containsExactlyElementsOf(departments);
    }

    private static User user(String name, String department) {
        return new User(UUID.randomUUID().toString(), name, department, List.of(), true);
    }

    private void member(String department, String... roles) {
        add("users", new User(SELF.toString(), "本人", department, List.of(roles), true));
    }

    private static ObjectNode readers(String id, List<String> pages, String scope, String... departments) {
        ObjectNode node = JSON.valueToTree(new Role(id, id, pages, List.of(), true));
        node.set("access", JSON.valueToTree(new RoleAccess.Rule(scope, List.of(departments), List.of())));
        return node;
    }

    private static ObjectNode editor(String id, String... actions) {
        ObjectNode node = JSON.valueToTree(new Role(id, id, EDITORS, EDITORS, true));
        node.set("access", JSON.valueToTree(new RoleAccess.Rule("SELF", List.of(), List.of(actions))));
        return node;
    }

    private void add(String section, Object body) {
        change(OWNER, "POST", section, null, body);
    }

    private void update(ObjectNode role) {
        change(OWNER, "PUT", "roles", role.path("id").textValue(), role);
    }

    private void change(UUID actor, String method, String section, String id, Object body) {
        service.change(actor, service.read(actor).revision(), method, section, id, body == null ? null : JSON.valueToTree(body));
    }

    private static void rejects(int status, ThrowingCallable action) {
        assertThatThrownBy(action).isInstanceOfSatisfying(SystemFailure.class,
                failure -> assertThat(failure.status).isEqualTo(status));
    }
}
