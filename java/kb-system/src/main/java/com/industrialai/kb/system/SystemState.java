package com.industrialai.kb.system;

import java.util.List;
import java.util.Map;

/**
 * 将本机系统数据与外部登记主体绑定。快照不包含任何登录或委派凭据。
 * 用户 ID 仅作为已认证主体的匹配条件，创建本地资料不能签发身份。
 */
record SystemState(int schema, String owner, int revision, Settings settings, List<User> users,
        List<Role> roles, List<Department> departments, List<Menu> menus, List<Dictionary> dictionaries,
        Map<String, Profile> profiles, Branding branding, Storage storage, SessionMonitor.Policy security,
        NoticeCenter.State notices, FileCenter.State files, ApplicationCenter.State applications,
        TaskCenter.State tasks, CodeGenerator.State generator,
        TenantCenter.State tenancy, ChannelCenter.State channels, List<ClientPolicy> clients,
        Map<String, RoleAccess.Rule> roleAccess, ImageCenter.State images, SmsLogCenter.State smsLogs,
        AccountGuard.State accounts, List<ObjectStoreProfile> objectStores) {

    static final int SCHEMA = 5;
    static final List<String> SECTIONS =
            List.of("users", "roles", "departments", "menus", "dictionaries", "settings");
    static final Settings DEFAULTS = new Settings("工业知识库", "", 10);
    static final Branding DEFAULT_BRANDING = new Branding("layers", "blue");
    static final Storage DEFAULT_STORAGE = new Storage(true, 320, 512);
    static final Profile EMPTY_PROFILE = new Profile("", "", "", "blue");

    SystemState {
        users = List.copyOf(users);
        roles = List.copyOf(roles);
        departments = List.copyOf(departments);
        menus = List.copyOf(menus);
        dictionaries = List.copyOf(dictionaries);
        profiles = Map.copyOf(profiles);
        clients = List.copyOf(clients);
        roleAccess = Map.copyOf(roleAccess);
        objectStores = List.copyOf(objectStores);
    }

    static SystemState initial(String owner) {
        return new SystemState(SCHEMA, owner, 1, DEFAULTS, List.of(), List.of(), List.of(), List.of(
                new Menu("users", "用户管理", "", 10, true, "users"),
                new Menu("roles", "角色管理", "", 20, true, "roles"),
                new Menu("departments", "部门管理", "", 30, true, "departments"),
                new Menu("menus", "菜单管理", "", 40, true, "menus"),
                new Menu("dictionaries", "字典管理", "", 50, true, "dictionaries"),
                new Menu("settings", "系统配置", "", 60, true, "settings")), List.of(), Map.of(),
                DEFAULT_BRANDING, DEFAULT_STORAGE, SessionMonitor.Policy.defaults(),
                NoticeCenter.initial(), FileCenter.initial(), ApplicationCenter.State.empty(),
                TaskCenter.State.empty(), CodeGenerator.State.empty(), TenantCenter.State.empty(),
                ChannelCenter.State.empty(), ClientPolicy.DEFAULTS, Map.of(),
                ImageCenter.State.empty(), SmsLogCenter.State.empty(), AccountGuard.State.empty(), List.of());
    }

    /** 后台只更新任务运行记录与下次执行时间，用户配置版本保持不变。 */
    SystemState withTaskProgress(TaskCenter.State progress) {
        return copy(revision, progress, tenancy);
    }

    SystemState withRevision(int version) {
        return copy(version, tasks, tenancy);
    }

    SystemState withTenancy(TenantCenter.State updated) {
        return copy(revision, tasks, updated);
    }

    private SystemState copy(int version, TaskCenter.State progress, TenantCenter.State updated) {
        return new SystemState(schema, owner, version, settings, users, roles, departments, menus, dictionaries,
                profiles, branding, storage, security, notices, files, applications, progress, generator, updated, channels, clients,
                roleAccess, images, smsLogs, accounts, objectStores);
    }

    interface Entry {
        String id();
        String name();
        boolean enabled();
    }

    interface Branch extends Entry {
        String parentId();
        int sort();
    }

    record User(String id, String name, String departmentId, List<String> roleIds, boolean enabled)
            implements Entry {
        User {
            roleIds = List.copyOf(roleIds);
        }
    }

    record Role(String id, String name, List<String> menuIds, List<String> writeMenuIds, boolean enabled)
            implements Entry {
        Role {
            menuIds = List.copyOf(menuIds);
            writeMenuIds = List.copyOf(writeMenuIds);
        }
    }

    record Department(String id, String name, String parentId, int sort, boolean enabled) implements Branch {
    }

    record Menu(String id, String name, String parentId, int sort, boolean enabled, String target) implements Branch {
    }

    record Dictionary(String id, String name, boolean enabled, List<Item> items) implements Entry {
        Dictionary {
            items = List.copyOf(items);
        }
    }

    record Item(String label, String value, int sort, boolean enabled, String color) {
    }

    record Profile(String nickname, String email, String phone, String avatar) {
    }

    record Branding(String logo, String theme) {
    }

    record Storage(boolean uploadEnabled, int maxFileKiB, int quotaKiB) {
    }

    record Settings(String title, String copyright, int pageSize) {
    }
}
