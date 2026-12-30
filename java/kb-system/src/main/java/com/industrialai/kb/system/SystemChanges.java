package com.industrialai.kb.system;

import java.time.Instant;
import java.util.ArrayList;
import java.util.HashSet;
import java.util.List;
import java.util.Set;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ArrayNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import com.industrialai.kb.system.SystemPolicy.View;
import com.industrialai.kb.system.SystemState.User;

/**
 * 在授权视图和原快照上构造候选数据。每个分支仅能修改其固定目标，
 * 所有新旧字段在同一次校验、版本比较和原子写入中提交。
 */
final class SystemChanges {

    private static final ObjectMapper JSON = new ObjectMapper();
    private static final Set<String> PERSONAL = Set.of("profile", "inbox", "files", "avatar", "password");
    private static final Set<String> ADMIN = Set.of("security", "storage", "notices", "imports", "grants",
            "applications", "tasks", "generator", "tenants", "plans", "sms", "mail", "clients", "smsLogs", "accountPolicy", "resets", "objectStore");

    private SystemChanges() {
    }

    static boolean known(String section) {
        return SystemState.SECTIONS.contains(section) || ADMIN.contains(section)
                || PERSONAL.contains(section) || "branding".equals(section) || "brandImages".equals(section);
    }

    static void authorize(View current, String section) {
        if (!known(section)) {
            throw SystemFailure.missing();
        }
        if (current.tenant() != null && !current.tenant().allows(section)) {
            throw SystemFailure.denied();
        }
        if (!current.admin() && !PERSONAL.contains(section)
                && !current.writable().contains(Set.of("branding", "brandImages").contains(section) ? "settings" : section)) {
            throw SystemFailure.denied();
        }
    }

    record Candidate(ObjectNode tree, ApplicationCenter.Issued issued) {
        @Override
        public String toString() {
            return "Candidate[redacted]";
        }
    }

    static Candidate apply(SystemState state, String actor, String method, String section, String id, JsonNode input,
            Instant now) {
        ObjectNode next = JSON.valueToTree(state);
        ApplicationCenter.Issued issued = null;
        switch (section) {
            case "objectStore" -> next.set("objectStores", JSON.valueToTree(ObjectStoreProfile.change(method, id, input)));
            case "avatar", "brandImages" -> next.set("images",
                    JSON.valueToTree(ImageCenter.change(state.images(), actor, method, section, id, input)));
            case "smsLogs" -> next.set("smsLogs", JSON.valueToTree(SmsLogCenter.change(state.smsLogs(), method, id, input)));
            case "accountPolicy", "password", "resets" -> next.set("accounts",
                    JSON.valueToTree(AccountGuard.change(state, actor, method, section, id, input, now)));
            case "roles" -> {
                ObjectNode access = (ObjectNode) next.get("roleAccess");
                if (input instanceof ObjectNode row && row.has("access")) {
                    ObjectNode copy = row.deepCopy();
                    access.set(row.path("id").asText(), copy.remove("access"));
                    input = copy;
                }
                edit((ArrayNode) next.get(section), method, id, input);
                if (method.equals("DELETE")) {
                    access.remove(id);
                }
            }
            case "clients" -> next.set(section, JSON.valueToTree(
                    ClientPolicy.change(state.clients(), method, id, input)));
            case "tenants", "plans" -> next.set("tenancy",
                    JSON.valueToTree(TenantCenter.change(state.tenancy(), method, section, id, input, now)));
            case "sms", "mail" -> next.set("channels",
                    JSON.valueToTree(ChannelCenter.change(state.channels(), method, section, id, input)));
            case "applications" -> {
                var change = ApplicationCenter.change(state, method, id, input, now);
                next.set(section, JSON.valueToTree(change.state()));
                issued = change.issued();
            }
            case "tasks" -> next.set(section, JSON.valueToTree(TaskCenter.change(state, method, id, input, now)));
            case "generator" -> next.set(section, JSON.valueToTree(CodeGenerator.change(state.generator(), method, id, input)));
            case "settings" -> singleton(next, section, method, id, input, SystemState.DEFAULTS);
            case "branding" -> singleton(next, section, method, id, input, SystemState.DEFAULT_BRANDING);
            case "storage" -> singleton(next, section, method, id, input, SystemState.DEFAULT_STORAGE);
            case "security" -> singleton(next, section, method, id, input, SessionMonitor.Policy.defaults());
            case "profile" -> {
                ObjectNode profiles = (ObjectNode) next.get("profiles");
                singleton(profiles, actor, method, id, input, SystemState.EMPTY_PROFILE);
                if (method.equals("DELETE")) {
                    profiles.remove(actor);
                }
            }
            case "files" -> next.set("files", JSON.valueToTree(FileCenter.change(
                    state.files(), state, actor, method, id, input, now)));
            case "notices", "inbox" -> next.set("notices", JSON.valueToTree(NoticeCenter.change(
                    state.notices(), state, actor, state.owner().equals(actor), method, section, id, input, now)));
            case "imports" -> importRows(next, method, id, input);
            case "grants" -> assign(next, state, method, id, input);
            default -> {
                edit((ArrayNode) next.get(section), method, id, input);
                if (section.equals("users") && method.equals("DELETE")) {
                    // 防止同一 UUID 再次建档后获得此前的私有资料或定向消息。
                    ((ObjectNode) next.get("profiles")).remove(id);
                    next.set("images", JSON.valueToTree(ImageCenter.removeUser(state.images(), id)));
                    next.set("accounts", JSON.valueToTree(AccountGuard.remove(state.accounts(), id)));
                    next.set("notices", JSON.valueToTree(NoticeCenter.removeUser(state.notices(), id)));
                    next.set("files", JSON.valueToTree(FileCenter.removeUser(state.files(), id)));
                }
                if (section.equals("dictionaries")) {
                    addColors(next);
                }
            }
        }
        next.put("revision", Math.incrementExact(state.revision()));
        return new Candidate(next, issued);
    }

    private static void singleton(ObjectNode target, String field, String method, String id, JsonNode input,
            Object defaults) {
        if (id != null || !(method.equals("PUT") || method.equals("DELETE"))) {
            throw SystemFailure.missing();
        }
        target.set(field, method.equals("DELETE") ? JSON.valueToTree(defaults) : input);
    }

    private static void edit(ArrayNode rows, String method, String id, JsonNode input) {
        if (method.equals("POST") && id == null) {
            rows.add(input);
            return;
        }
        if (id == null || !(method.equals("PUT") || method.equals("DELETE"))) {
            throw SystemFailure.missing();
        }
        for (int index = 0; index < rows.size(); index++) {
            if (id.equals(rows.get(index).get("id").textValue())) {
                if (method.equals("DELETE")) {
                    rows.remove(index);
                } else if (id.equals(input.path("id").textValue())) {
                    rows.set(index, input);
                } else {
                    throw SystemFailure.invalid("不能修改已有标识");
                }
                return;
            }
        }
        throw SystemFailure.missing();
    }

    /** 批量导入只能追加，不能凭导入的资料静默覆盖已有用户、角色或部门。 */
    private static void importRows(ObjectNode next, String method, String section, JsonNode input) {
        if (!"POST".equals(method) || !("users".equals(section) || "departments".equals(section))) {
            throw SystemFailure.missing();
        }
        if (input.size() != 1 || !(input.get("rows") instanceof ArrayNode rows)
                || rows.isEmpty() || rows.size() > 256) {
            throw SystemFailure.invalid("导入文件须包含 1 到 256 条记录");
        }
        ((ArrayNode) next.get(section)).addAll(rows);
    }

    record Grant(List<String> userIds, boolean assign) {
        Grant {
            userIds = List.copyOf(userIds);
        }
    }

    /** 批量授权只增删一个明确的角色，不修改其他角色或账号状态。 */
    private static void assign(ObjectNode next, SystemState state, String method, String role, JsonNode input) {
        if (!method.equals("POST") || state.roles().stream().noneMatch(item -> item.id().equals(role))) {
            throw SystemFailure.missing();
        }
        Grant grant = SystemService.parse(input, Grant.class);
        Set<String> ids = new HashSet<>(grant.userIds());
        if (ids.isEmpty() || ids.size() != grant.userIds().size()) {
            throw SystemFailure.invalid("请至少选择一个用户，不能重复选择");
        }
        ArrayNode users = (ArrayNode) next.get("users");
        for (int i = 0; i < state.users().size(); i++) {
            User user = state.users().get(i);
            if (ids.remove(user.id())) {
                var roles = new ArrayList<>(user.roleIds());
                if (grant.assign() && !roles.contains(role)) {
                    roles.add(role);
                } else if (!grant.assign()) {
                    roles.remove(role);
                }
                ((ObjectNode) users.get(i)).set("roleIds", JSON.valueToTree(roles));
            }
        }
        if (!ids.isEmpty()) {
            throw SystemFailure.conflict("包含未知用户，未变更任何授权");
        }
    }

    /** 旧快照只在内存中升级。非旧版字段或伪造的版本均拒绝，原文件保留至首次成功写入。 */
    static JsonNode upgrade(JsonNode tree, String owner) {
        if (!(tree instanceof ObjectNode previous) || !tree.path("schema").isInt()) {
            return tree;
        }
        int schema = tree.get("schema").intValue();
        if (schema == 4 || schema == 5) {
            ObjectNode updated = previous.deepCopy();
            // 快照只能有一层租户，按原版本逐个升级子空间，不允许旧结构携带新版授权或凭据。
            for (JsonNode node : updated.path("tenancy").path("spaces")) {
                if (!(node instanceof ObjectNode child) || !child.path("schema").isInt()
                        || child.path("schema").intValue() != schema || !child.path("tenancy").path("spaces").isEmpty()) {
                    throw SystemFailure.invalid("租户快照版本或嵌套层级无效");
                }
                upgradeAccountFormat(child, schema);
            }
            upgradeAccountFormat(updated, schema);
            return updated;
        }
        if (schema == 2 || schema == 3) {
            if (previous.has("tenancy") || previous.has("channels") || previous.has("clients")) {
                throw SystemFailure.invalid("旧版快照中不能包含租户或通信配置");
            }
            ObjectNode updated = previous.deepCopy();
            updated.set("tenancy", JSON.valueToTree(TenantCenter.State.empty()));
            updated.set("clients", JSON.valueToTree(ClientPolicy.DEFAULTS));
            updated.set("channels", JSON.valueToTree(ChannelCenter.State.empty()));
            upgradeFour(updated);
            if (schema == 3) {
                return updated;
            }
            // 仅补入本次引入的三个空集合。任何伪装成旧版本的新字段都拒绝，旧字段仍须完整校验。
            if (previous.has("applications") || previous.has("tasks") || previous.has("generator")) {
                throw SystemFailure.invalid("旧版快照存在不兼容的功能数据");
            }
            updated.set("applications", JSON.valueToTree(ApplicationCenter.State.empty()));
            updated.set("tasks", JSON.valueToTree(TaskCenter.State.empty()));
            updated.set("generator", JSON.valueToTree(CodeGenerator.State.empty()));
            return updated;
        }
        if (schema != 1) {
            return tree;
        }
        Set<String> required = Set.of("schema", "owner", "revision", "settings", "users",
                "roles", "departments", "menus", "dictionaries");
        if (previous.size() != required.size() || !required.stream().allMatch(previous::has)) {
            throw SystemFailure.invalid("旧版快照结构无效");
        }
        for (JsonNode dictionary : previous.path("dictionaries")) {
            for (JsonNode item : dictionary.path("items")) {
                if (item.has("color")) {
                    throw SystemFailure.invalid("旧版字典项含未知字段");
                }
            }
        }
        ObjectNode updated = JSON.valueToTree(SystemState.initial(owner));
        updated.setAll(previous);
        updated.put("schema", SystemState.SCHEMA);
        addColors(updated);
        return updated;
    }

    private static void upgradeAccountFormat(ObjectNode updated, int schema) {
        if (schema == 4) {
            upgradeFour(updated);
            return;
        }
        if (!(updated.get("accounts") instanceof ObjectNode accounts) || accounts.has("usernames")) {
            throw SystemFailure.invalid("第 5 版快照缺少账号配置或含有未支持的登录名");
        }
        // 旧密码只能配合登记凭据使用，升级不能暗中授予新的登录方式。
        accounts.putObject("usernames");
        updated.put("schema", SystemState.SCHEMA);
    }

    private static void upgradeFour(ObjectNode updated) {
        if (updated.has("roleAccess") || updated.has("images") || updated.has("smsLogs") || updated.has("accounts")
                || updated.has("objectStores")) {
            throw SystemFailure.invalid("旧版快照中不能出现新版字段");
        }
        updated.putObject("roleAccess");
        updated.putArray("objectStores");
        updated.set("images", JSON.valueToTree(ImageCenter.State.empty()));
        updated.set("smsLogs", JSON.valueToTree(SmsLogCenter.State.empty()));
        updated.set("accounts", JSON.valueToTree(AccountGuard.State.empty()));
        updated.put("schema", SystemState.SCHEMA);
    }

    private static void addColors(ObjectNode next) {
        for (JsonNode dictionary : next.path("dictionaries")) {
            for (JsonNode item : dictionary.path("items")) {
                if (item instanceof ObjectNode row && !row.has("color")) {
                    row.put("color", "blue");
                }
            }
        }
    }
}
