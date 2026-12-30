package com.industrialai.kb.system;

import static com.industrialai.kb.system.SystemFailure.conflict;
import static com.industrialai.kb.system.SystemFailure.invalid;
import static com.industrialai.kb.system.SystemFailure.missing;

import java.text.Normalizer;
import java.time.Instant;
import java.time.OffsetDateTime;
import java.time.format.DateTimeParseException;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.HashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;

import com.fasterxml.jackson.databind.JsonNode;
import com.industrialai.kb.common.util.ProtocolJson;
import com.industrialai.kb.system.SystemState.Entry;

/**
 * 平台管理套餐与租户绑定。每个租户拥有独立的单层空间，
 * 路由只认已认证主体，停用和过期均保留原成员归属及占用名额。
 */
final class TenantCenter {
    static final Set<String> FEATURES = Set.of("organization", "dictionaries", "settings", "notices", "files",
            "applications", "tasks", "generator", "sms", "mail");

    private TenantCenter() {
    }

    record Plan(String id, String name, List<String> features, int maxUsers, boolean enabled, String description)
            implements Entry {
        Plan {
            features = List.copyOf(features);
        }
    }

    record Tenant(String id, String name, String adminId, String planId, String contact, String phone,
            String expiresAt, boolean enabled) implements Entry {
        boolean active(Plan plan, Instant now) {
            return enabled && plan.enabled() && planId.equals(plan.id()) && now.isBefore(expiry(expiresAt));
        }

        Tenant disabled() {
            return new Tenant(id, name, adminId, planId, contact, phone, expiresAt, false);
        }
    }

    record State(List<Plan> plans, List<Tenant> tenants, Map<String, SystemState> spaces) {
        State {
            plans = List.copyOf(plans);
            tenants = List.copyOf(tenants);
            spaces = Map.copyOf(spaces);
        }

        static State empty() {
            return new State(List.of(), List.of(), Map.of());
        }

        Plan plan(String planId) {
            return plans.stream().filter(row -> row.id().equals(planId)).findFirst()
                    .orElseThrow(() -> conflict("租户关联的套餐不存在"));
        }

        State withSpace(String id, SystemState updated) {
            var copy = new HashMap<>(spaces);
            if (copy.replace(id, updated) == null) {
                throw missing();
            }
            return new State(plans, tenants, copy);
        }

        @Override
        public String toString() {
            return "TenantCenter.State[已隐藏]";
        }
    }

    record TenantView(String id, String name, String adminId, String planId, String contact, String phone,
            String expiresAt, boolean enabled, int members) {
    }

    record View(List<Plan> plans, List<TenantView> tenants) {
    }

    /** 平台只能看绑定信息及席位数，不能通过快照查看租户的用户明细、文件或应用。 */
    static View view(State state) {
        return new View(state.plans(), state.tenants().stream().map(row -> new TenantView(row.id(), row.name(),
                row.adminId(), row.planId(), row.contact(), row.phone(), row.expiresAt(), row.enabled(),
                members(state.spaces().get(row.id())))).toList());
    }

    static void validate(SystemState root) {
        Set<String> subjects = new HashSet<>();
        register(subjects, root);
        validate(root.tenancy(), subjects);
    }

    /** 同一主体在平台及所有空间只能出现一次，防止通过添加普通账号接管其他租户管理员。 */
    private static void register(Set<String> subjects, SystemState space) {
        register(subjects, space.owner());
        space.users().forEach(user -> register(subjects, user.id()));
    }

    private static void register(Set<String> subjects, String subject) {
        try {
            if (!ProtocolJson.uuid(subject).toString().equals(subject)) {
                throw invalid("账号标识须为规范小写 UUID");
            }
        } catch (IllegalArgumentException malformed) {
            throw invalid("账号标识须为规范小写 UUID");
        }
        if (!subjects.add(subject)) {
            throw conflict("账号标识已被占用，请使用独立的登记主体");
        }
    }

    private static int members(SystemState space) {
        return 1 + space.users().size();
    }

    private static void validate(State state, Set<String> subjects) {
        checkDistinct(state.plans());
        checkDistinct(state.tenants());
        for (Plan plan : state.plans()) {
            SystemPolicy.text(plan.description(), 0, 200);
            if (plan.features().isEmpty() || !FEATURES.containsAll(plan.features())
                    || new HashSet<>(plan.features()).size() != plan.features().size()) {
                throw invalid("套餐需选择至少一个有效功能，且功能不能重复");
            }
            if (plan.maxUsers() < 1 || plan.maxUsers() > 256) {
                throw invalid("套餐人数上限须为 1 至 256，包含租户管理员");
            }
        }
        if (state.tenants().size() != state.spaces().size()) {
            throw invalid("租户和独立空间数量不一致");
        }
        for (Tenant tenant : state.tenants()) {
            SystemPolicy.text(tenant.contact(), 0, 48);
            if (!tenant.phone().isEmpty() && !tenant.phone().matches("\\+?[0-9]{6,20}")) {
                throw invalid("电话只允许 6 到 20 位数字及可选的加号前缀");
            }
            // 已过期的快照仍可恢复、续期和停用。是否允许访问由请求时钟判断。
            expiry(tenant.expiresAt());
            SystemState space = state.spaces().get(tenant.id());
            if (space == null || !space.owner().equals(tenant.adminId()) || !space.tenancy().equals(State.empty())) {
                throw invalid("租户空间缺失、管理员不一致或包含嵌套租户");
            }
            register(subjects, space);
            if (members(space) > state.plan(tenant.planId()).maxUsers()) {
                throw conflict("人数超过所选套餐上限，管理员和已停用用户均占用名额");
            }
        }
    }

    private static void checkDistinct(List<? extends Entry> rows) {
        if (rows.size() > 32) {
            throw invalid("租户和套餐各最多 32 条");
        }
        Set<String> ids = new HashSet<>();
        Set<String> names = new HashSet<>();
        for (Entry row : rows) {
            SystemPolicy.key(row.id());
            SystemPolicy.text(row.name(), 1, 48);
            if (!ids.add(row.id()) || !names.add(Normalizer.normalize(row.name(), Normalizer.Form.NFKC)
                    .toLowerCase(Locale.ROOT))) {
                throw conflict("同类记录的标识和名称均不能重复");
            }
        }
    }

    private static Instant expiry(String text) {
        try {
            if (text.endsWith("Z") && text.length() <= 30 && text.indexOf('-') == 4) {
                return OffsetDateTime.parse(text).toInstant();
            }
        } catch (DateTimeParseException malformed) {
            // 不回显可能包含其他输入的原始时间字段。
        }
        throw invalid("租户到期时间须为以 Z 结尾的 UTC 时间");
    }

    /** 仅构造新快照，平台账号冲突由提交前的完整快照校验补充检查。 */
    static State change(State state, String method, String section, String id, JsonNode input, Instant now) {
        boolean delete = "DELETE".equals(method) && id != null && input == null;
        if (!delete && !("POST".equals(method) && id == null || "PUT".equals(method) && id != null)) {
            throw missing();
        }
        if (!delete && (input == null || !input.isObject())) {
            throw invalid("请填写套餐或租户资料");
        }

        var plans = new ArrayList<>(state.plans());
        var tenants = new ArrayList<>(state.tenants());
        var spaces = new HashMap<>(state.spaces());
        switch (section) {
            case "plans" -> {
                Plan old = existing(plans, id);
                Plan saved = edit(plans, old, input, Plan.class);
                for (Tenant tenant : tenants) {
                    if (old != null && !old.equals(saved) && tenant.planId().equals(id)) {
                        if (saved == null) {
                            throw conflict("套餐仍有关联租户，请先更换套餐");
                        }
                        bump(spaces, tenant.id());
                    }
                }
            }
            case "tenants" -> {
                Tenant old = existing(tenants, id);
                Tenant saved = edit(tenants, old, input, Tenant.class);
                if (saved == null) {
                    // 清空资料必须先在租户内部完成。版本号变化本身不构成业务数据。
                    if (!spaces.get(id).withRevision(1).equals(SystemState.initial(old.adminId()))) {
                        throw conflict("租户仍有业务数据或自定义配置，不能删除");
                    }
                    spaces.remove(id);
                } else {
                    checkBinding(state, old, saved, now);
                    if (old == null) {
                        spaces.put(saved.id(), SystemState.initial(saved.adminId()));
                    } else if (!old.equals(saved)) {
                        bump(spaces, id);
                    }
                }
            }
            default -> throw missing();
        }
        State next = new State(plans, tenants, spaces);
        validate(next, new HashSet<>());
        return next;
    }

    private static void checkBinding(State state, Tenant old, Tenant saved, Instant now) {
        if (old != null && !old.adminId().equals(saved.adminId())) {
            throw invalid("不能更换已绑定的租户管理员");
        }
        boolean disablingExpired = old != null && saved.equals(old.disabled());
        if (!expiry(saved.expiresAt()).isAfter(now) && !disablingExpired) {
            throw invalid("请将租户到期时间设为将来时间");
        }
        if (!state.plan(saved.planId()).enabled()
                && (old == null || !old.planId().equals(saved.planId()) || saved.enabled() && !old.enabled())) {
            throw conflict("新建、切换套餐或启用租户时请选择已启用的套餐");
        }
    }

    /** 套餐或绑定变化后旧页面的版本必须失效，避免旧授权下发起的请求延迟落盘。 */
    private static void bump(Map<String, SystemState> spaces, String id) {
        SystemState current = spaces.get(id);
        spaces.put(id, current.withRevision(Math.incrementExact(current.revision())));
    }

    private static <T extends Entry> T existing(List<T> rows, String id) {
        return id == null ? null : rows.stream().filter(row -> row.id().equals(id)).findFirst()
                .orElseThrow(SystemFailure::missing);
    }

    private static <T extends Entry> T edit(List<T> rows, T old, JsonNode input, Class<T> type) {
        if (input == null) {
            if (old.enabled()) {
                throw conflict("请先停用，再执行删除");
            }
            rows.remove(old);
            return null;
        }
        T saved = SystemService.parse(input, type);
        if (old == null) {
            rows.add(0, saved);
        } else if (!old.id().equals(saved.id())) {
            throw invalid("不能修改已有标识");
        } else {
            rows.set(rows.indexOf(old), saved);
        }
        return saved;
    }
}
