package com.industrialai.kb.system;

import static com.industrialai.kb.system.SystemFailure.conflict;
import static com.industrialai.kb.system.SystemFailure.invalid;
import static com.industrialai.kb.system.SystemState.SECTIONS;

import java.time.Instant;
import java.util.Comparator;
import java.util.HashMap;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.regex.Pattern;

import com.industrialai.kb.common.util.ProtocolJson;
import com.industrialai.kb.system.SystemState.Branch;
import com.industrialai.kb.system.SystemState.Department;
import com.industrialai.kb.system.SystemState.Dictionary;
import com.industrialai.kb.system.SystemState.Entry;
import com.industrialai.kb.system.SystemState.Item;
import com.industrialai.kb.system.SystemState.Menu;
import com.industrialai.kb.system.SystemState.Role;
import com.industrialai.kb.system.SystemState.Settings;
import com.industrialai.kb.system.SystemState.User;

/**
 * 整体校验候选快照，同时生成当前版本的授权索引。启动恢复与每次写入走同一套检查。
 * 目录没有业务权限，授予页面也只会开放固定的管理资源，不能传入自定义路由或代码。
 */
final class SystemPolicy {

    private static final Pattern KEY = Pattern.compile("[a-z][a-z0-9_-]{0,31}");
    private static final Set<String> DELEGABLE = Set.of("dictionaries", "settings");
    private static final Set<String> COLORS = Set.of("blue", "green", "purple", "orange", "gray", "red");
    private static final Pattern MAIL = Pattern.compile("[A-Za-z0-9_+.-]+@[A-Za-z0-9.-]+\\.[A-Za-z]{2,24}");
    private static final Comparator<Branch> ORDER = Comparator.comparingInt(Branch::sort).thenComparing(Branch::id);

    private final SystemState state;
    private final Map<String, User> users;
    private final Map<String, Role> roles;
    private final Map<String, Department> departments;
    private final Map<String, Menu> menus;

    SystemPolicy(SystemState state, String administrator) {
        this.state = state;
        if (state.schema() != SystemState.SCHEMA || !administrator.equals(state.owner()) || state.revision() < 1) {
            throw invalid("配置版本或管理主体不匹配");
        }
        Settings settings = state.settings();
        text(settings.title(), 1, 48);
        text(settings.copyright(), 0, 100);
        if (settings.pageSize() != 10 && settings.pageSize() != 20 && settings.pageSize() != 50) {
            throw invalid("每页条数须为 10、20 或 50");
        }
        users = index(state.users());
        roles = index(state.roles());
        departments = index(state.departments());
        menus = index(state.menus());
        index(state.dictionaries());
        if (users.containsKey(administrator)) {
            throw conflict("本机管理员由启动配置指定，不可添加到普通用户列表");
        }
        checkTree(departments);
        checkTree(menus);
        for (Menu menu : state.menus()) {
            if (!menu.target().isEmpty() && !SECTIONS.contains(menu.target())) {
                throw invalid("请选择已有管理页面或目录");
            }
        }
        for (Role role : state.roles()) {
            checkRole(role);
        }
        for (User user : state.users()) {
            if (!user.departmentId().isEmpty() && !departments.containsKey(user.departmentId())) {
                throw conflict("用户关联的部门不存在，请先调整用户归属");
            }
            checkDistinct(user.roleIds());
            if (!roles.keySet().containsAll(user.roleIds())) {
                throw conflict("用户关联的角色不存在，请先调整用户角色");
            }
        }
        for (Dictionary dictionary : state.dictionaries()) {
            checkItems(dictionary);
        }
        checkPreferences();
        SessionMonitor.validate(state.security());
        NoticeCenter.validate(state.notices(), state);
        FileCenter.validate(state.files(), state);
        ApplicationCenter.validate(state.applications(), state);
        TaskCenter.validate(state.tasks());
        CodeGenerator.validate(state.generator());
        ChannelCenter.validate(state.channels());
        ClientPolicy.validate(state.clients());
        RoleAccess.validate(state, roles.keySet(), departments.keySet());
        ImageCenter.validate(state);
        SmsLogCenter.validate(state.smsLogs());
        AccountGuard.validate(state);
        ObjectStoreProfile.validate(state.objectStores());
    }

    private void checkPreferences() {
        var storage = state.storage();
        if (storage.maxFileKiB() < 1 || storage.maxFileKiB() > 320
                || storage.quotaKiB() < storage.maxFileKiB() || storage.quotaKiB() > 512) {
            throw invalid("单文件上限为 1 到 320 KiB，每人配额不得更小且至多 512 KiB");
        }
        if (!Set.of("layers", "book", "cube").contains(state.branding().logo())
                || !Set.of("blue", "green", "purple").contains(state.branding().theme())) {
            throw invalid("请选择内置标志和主题");
        }
        state.profiles().forEach((subject, profile) -> {
            if (!state.owner().equals(subject) && !users.containsKey(subject)) {
                throw conflict("个人资料关联的账号不存在");
            }
            text(profile.nickname(), 0, 32);
            if (!COLORS.contains(profile.avatar())) {
                throw invalid("请选择头像颜色");
            }
            if (!profile.email().isEmpty() && (profile.email().length() > 100
                    || !MAIL.matcher(profile.email()).matches() || profile.email().contains(".."))) {
                throw invalid("邮箱格式无效");
            }
            if (!profile.phone().isEmpty() && !profile.phone().matches("\\+?[0-9]{6,20}")) {
                throw invalid("电话只允许 6 到 20 位数字及可选的加号前缀");
            }
        });
    }

    private static <T extends Entry> Map<String, T> index(List<T> rows) {
        if (rows.size() > 256) {
            throw invalid("每类管理对象最多 256 条");
        }
        Map<String, T> result = new HashMap<>();
        for (T row : rows) {
            text(row.name(), 1, 48);
            if (row instanceof User) {
                try {
                    if (!ProtocolJson.uuid(row.id()).toString().equals(row.id())) {
                        throw new IllegalArgumentException();
                    }
                } catch (IllegalArgumentException badId) {
                    throw invalid("用户标识须为规范小写 UUID");
                }
            } else {
                key(row.id());
            }
            if (result.put(row.id(), row) != null) {
                throw conflict("标识已存在，请使用其他标识");
            }
        }
        return result;
    }

    private static void checkTree(Map<String, ? extends Branch> index) {
        for (Branch start : index.values()) {
            sort(start.sort());
            Branch current = start;
            Set<String> visited = new HashSet<>();
            while (!current.parentId().isEmpty()) {
                if (!visited.add(current.id()) || visited.size() >= 12) {
                    throw conflict("上级关系不能成环，层级不能超过 12 层");
                }
                current = index.get(current.parentId());
                if (current == null || current instanceof Menu menu && !menu.target().isEmpty()) {
                    throw conflict("上级不存在或不是目录，请先调整下级归属");
                }
            }
        }
    }

    private void checkRole(Role role) {
        checkDistinct(role.menuIds());
        checkDistinct(role.writeMenuIds());
        if (!role.menuIds().containsAll(role.writeMenuIds())) {
            throw invalid("编辑权限须同时授予查看权限");
        }
        for (String id : role.menuIds()) {
            Menu menu = menus.get(id);
            if (menu == null || menu.target().isEmpty()) {
                throw conflict("角色关联的页面不存在，请先调整角色授权");
            }
            if (role.writeMenuIds().contains(id) && !DELEGABLE.contains(menu.target())) {
                throw invalid("仅可委派字典和系统配置的编辑权限");
            }
        }
    }

    private static void checkDistinct(List<String> ids) {
        if (ids.size() > 256 || new HashSet<>(ids).size() != ids.size()) {
            throw invalid("关联标识重复或过多");
        }
    }

    private static void checkItems(Dictionary dictionary) {
        if (dictionary.items().size() > 100) {
            throw invalid("单个字典最多 100 项");
        }
        Set<String> values = new HashSet<>();
        for (Item item : dictionary.items()) {
            text(item.label(), 1, 48);
            key(item.value());
            sort(item.sort());
            if (!COLORS.contains(item.color())) {
                throw invalid("请选择字典标签颜色");
            }
            if (!values.add(item.value())) {
                throw conflict("同一字典内的选项值不能重复");
            }
        }
    }

    static void text(String value, int min, int max) {
        if (!ProtocolJson.textWithin(value, min, max) || !value.equals(ProtocolJson.trimQuestion(value))
                || value.codePoints().anyMatch(point -> Character.isISOControl(point)
                        || Character.getType(point) == Character.FORMAT)) {
            throw invalid("请检查名称、标签或站点文字的长度、首尾空格及控制字符");
        }
    }

    static void key(String key) {
        if (!KEY.matcher(key).matches()) {
            throw invalid("标识须以小写字母开头，仅含小写字母、数字、短横线或下划线，最长 32 位");
        }
    }

    private static void sort(int sort) {
        if (sort < 0 || sort > 9999) {
            throw invalid("排序须为 0 到 9999 的整数");
        }
    }

    /** 已分配的菜单如果换绑其他页面，会让原授权隐式转移。要求管理员先解除所有关联。 */
    void checkTargets(SystemState next) {
        for (Menu menu : next.menus()) {
            Menu original = menus.get(menu.id());
            if (original != null && !original.target().equals(menu.target())
                    && roles.values().stream().anyMatch(role -> role.menuIds().contains(menu.id()))) {
                throw conflict("请先解除角色授权，再更换菜单页面");
            }
        }
    }

    private static boolean active(String id, Map<String, ? extends Branch> tree) {
        while (!id.isEmpty()) {
            Branch current = tree.get(id);
            if (!current.enabled()) {
                return false;
            }
            id = current.parentId();
        }
        return true;
    }

    /**
     * 关闭上级部门使成员失去管理入口，关闭目录则撤销整条下级路径。
     * 每次访问按当前版本重新计算，角色并集只保留已启用路径上的页面及对应操作。
     */
    boolean accessible(String subject) {
        User user = users.get(subject);
        return state.owner().equals(subject) || user != null && user.enabled() && active(user.departmentId(), departments);
    }

    /** 租户只能看到本租户的套餐信息。配置项、成员角色和套餐权限在每次请求取交集。 */
    record TenantScope(String id, String name, String planName, String expiresAt, int maxUsers, int members,
            List<String> features) {
        boolean allows(String section) {
            return switch (section) {
                case "users", "roles", "departments", "menus", "imports", "grants" -> features.contains("organization");
                case "branding", "brandImages" -> features.contains("settings");
                case "storage", "objectStore" -> features.contains("files");
                case "inbox" -> features.contains("notices");
                case "smsLogs" -> features.contains("sms");
                case "resets" -> features.contains("organization");
                case "avatar", "password", "accountPolicy", "profile", "security", "online", "logs", "clients" -> true;
                case "tenants", "plans" -> false;
                default -> features.contains(section);
            };
        }
    }

    View view(String subject, TenantScope scope, Instant now) {
        boolean admin = state.owner().equals(subject);
        Set<String> visible = new HashSet<>();
        Set<String> actions = new HashSet<>();
        var userScope = new RoleAccess.Selection(users.get(subject), departments);
        var deptScope = new RoleAccess.Selection(users.get(subject), departments);
        Set<String> readable = new HashSet<>();
        Set<String> writable = new HashSet<>();
        String displayName = scope == null ? "本机管理员" : "租户管理员";
        if (admin) {
            readable.addAll(SECTIONS);
            writable.addAll(SECTIONS);
            visible.addAll(menus.keySet());
        } else {
            User user = users.get(subject);
            if (!accessible(subject)) {
                throw SystemFailure.denied();
            }
            displayName = user.name();
            for (String roleId : user.roleIds()) {
                Role role = roles.get(roleId);
                if (!role.enabled()) {
                    continue;
                }
                for (String id : role.menuIds()) {
                    if (!active(id, menus)) {
                        continue;
                    }
                    Menu menu = menus.get(id);
                    if (scope != null && !scope.allows(menu.target())) {
                        continue;
                    }
                    readable.add(menu.target());
                    var rule = state.roleAccess().getOrDefault(role.id(), RoleAccess.LEGACY);
                    if (menu.target().equals("users")) {
                        userScope.include(rule);
                    }
                    if (menu.target().equals("departments")) {
                        deptScope.include(rule);
                    }
                    if (role.writeMenuIds().contains(id)) {
                        for (String action : rule.actions()) {
                            String target = action.startsWith("dictionaries.") ? "dictionaries" : "settings";
                            if (target.equals(menu.target())) {
                                writable.add(target);
                                actions.add(action);
                            }
                        }
                    }
                    for (String node = id; !node.isEmpty(); node = menus.get(node).parentId()) {
                        visible.add(node);
                    }
                }
            }
        }
        if (scope != null) {
            readable.removeIf(section -> !scope.allows(section));
            writable.removeIf(section -> !scope.allows(section));
            visible.removeIf(id -> {
                String target = menus.get(id).target();
                return !target.isEmpty() && !scope.allows(target);
            });
        }
        User account = users.get(subject);
        var profile = state.profiles().getOrDefault(subject, SystemState.EMPTY_PROFILE);
        String department = admin || account.departmentId().isEmpty()
                ? "" : departments.get(account.departmentId()).name();
        List<String> granted = admin ? List.of(displayName) : account.roleIds().stream()
                .map(roles::get).filter(Role::enabled).map(Role::name).toList();
        boolean files = scope == null || scope.allows("files");
        boolean sms = admin && (scope == null || scope.allows("sms"));
        boolean mail = admin && (scope == null || scope.allows("mail"));
        return new View(state.revision(), admin, displayName, SECTIONS.stream().filter(writable::contains).toList(),
                state.settings(), !readable.contains("users") ? List.of() : admin ? state.users()
                        : state.users().stream().filter(userScope::user).map(user -> new User(user.id(), user.name(),
                                readable.contains("departments") && deptScope.department(user.departmentId()) ? user.departmentId() : "",
                                readable.contains("roles") ? user.roleIds() : List.of(), user.enabled())).toList(),
                readable.contains("roles") ? state.roles() : List.of(),
                readable.contains("departments") ? state.departments().stream()
                        .filter(d -> admin || deptScope.department(d.id())).map(d -> admin ? d : deptScope.project(d))
                        .sorted(ORDER).toList() : List.of(),
                state.menus().stream().filter(menu -> visible.contains(menu.id())).sorted(ORDER).toList(),
                readable.contains("dictionaries") ? state.dictionaries() : List.of(),
                profile, department, granted, state.branding(), admin && files ? state.storage() : null,
                !admin ? null : scope == null ? state.security() : state.security().tenantSettings(),
                scope == null || scope.allows("notices")
                        ? NoticeCenter.view(state.notices(), subject, admin, now) : null,
                files ? FileCenter.view(state.files(), subject, state.storage()) : null,
                admin && (scope == null || scope.allows("applications"))
                        ? ApplicationCenter.view(state.applications()) : null,
                admin && (scope == null || scope.allows("tasks")) ? state.tasks() : null,
                admin && (scope == null || scope.allows("generator")) ? state.generator() : null,
                scope, admin && scope == null ? TenantCenter.view(state.tenancy()) : null,
                sms || mail ? ChannelCenter.view(state.channels(), sms, mail) : null,
                admin ? state.clients() : null,
                admin && readable.contains("roles") ? state.roleAccess() : Map.of(),
                RoleAccess.ACTIONS.stream().filter(action -> admin
                        ? writable.contains(action.startsWith("dictionaries.") ? "dictionaries" : "settings")
                        : actions.contains(action)).toList(),
                ImageCenter.view(state.images(), subject), sms ? state.smsLogs() : null,
                AccountGuard.view(state.accounts(), subject, admin, now),
                admin && readable.contains("users") ? state.accounts().usernames() : Map.of(),
                admin && files && !state.objectStores().isEmpty() ? state.objectStores().get(0) : null);
    }

    record View(int revision, boolean admin, String displayName, List<String> writable, Settings settings,
            List<User> users, List<Role> roles, List<Department> departments, List<Menu> menus,
            List<Dictionary> dictionaries, SystemState.Profile profile, String department, List<String> grantedRoles,
            SystemState.Branding branding, SystemState.Storage storage, SessionMonitor.Settings security,
            NoticeCenter.View notices, FileCenter.View files, ApplicationCenter.View applications,
            TaskCenter.State tasks, CodeGenerator.State generator, TenantScope tenant, TenantCenter.View tenancy,
            ChannelCenter.View channels, List<ClientPolicy> clients,
            Map<String, RoleAccess.Rule> roleAccess, List<String> actions, ImageCenter.View images,
            SmsLogCenter.State smsLogs, AccountGuard.View account, Map<String, String> usernames, ObjectStoreProfile objectStore) {
    }
}
