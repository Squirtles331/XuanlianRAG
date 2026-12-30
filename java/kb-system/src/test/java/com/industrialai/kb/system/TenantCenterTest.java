package com.industrialai.kb.system;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

import java.time.Instant;
import java.util.List;
import java.util.Map;
import java.util.UUID;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ObjectNode;
import com.industrialai.kb.system.TenantCenter.State;
import com.industrialai.kb.system.TenantCenter.Tenant;
import org.assertj.core.api.ThrowableAssert.ThrowingCallable;
import org.junit.jupiter.api.Test;

/** 用独立虚构主体验证套餐、成员归属、旧版本失效与停用删除边界。 */
class TenantCenterTest {
    private static final ObjectMapper JSON = new ObjectMapper();
    private static final Instant NOW = Instant.parse("2026-12-30T10:00:00Z");
    private static final Instant END = NOW.plusSeconds(7200);
    private final String platform = uuid();
    private final String admin = uuid();
    private State state = State.empty();

    @Test
    void platformProjectionShowsSeatCountButNoTenantData() {
        create();
        String member = uuid();
        state = state.withSpace("a", addMember(space("a"), member));
        TenantCenter.validate(root());
        assertThat(TenantCenter.view(state).tenants().get(0).members()).isEqualTo(2);
        var view = JSON.valueToTree(TenantCenter.view(state));
        assertThat(view.size()).isEqualTo(2);
        assertThat(view.has("spaces")).isFalse();
        assertThat(view.toString()).doesNotContain(member, "profiles", "files", "security");
        SystemState restored = SystemService.parse(JSON.valueToTree(root()), SystemState.class);
        TenantCenter.validate(restored);
        assertThat(restored).isEqualTo(root());
    }

    @Test
    void disabledAndExpiredAccountsStillBelongToOneSpace() {
        create();
        change("PUT", "tenants", "a", tenant("a", admin).put("enabled", false), END);
        change("POST", "tenants", null, tenant("b", uuid()), NOW);
        var member = uuid();
        state = state.withSpace("a", addMember(space("a"), member));
        rejects(409, () -> TenantCenter.validate(addMember(root(), admin)));
        rejects(409, () -> TenantCenter.validate(addMember(root(), member)));
        rejects(409, () -> TenantCenter.validate(root().withTenancy(
                state.withSpace("a", addMember(space("a"), platform)))));
        rejects(409, () -> TenantCenter.validate(root().withTenancy(
                state.withSpace("b", addMember(space("b"), admin)))));
        rejects(409, () -> TenantCenter.validate(root().withTenancy(
                state.withSpace("b", addMember(space("b"), member)))));
        rejects(409, () -> change("POST", "tenants", null, tenant("c", member), NOW));
        rejects(409, () -> change("POST", "tenants", null, tenant("c", admin), NOW));
        State invalid = TenantCenter.change(state, "POST", "tenants", null, tenant("c", platform), NOW);
        rejects(409, () -> TenantCenter.validate(root().withTenancy(invalid)));
    }

    @Test
    void planChangesInvalidateExactlyTheAffectedSpaces() {
        create();
        change("POST", "plans", null, plan("plus"), NOW);
        change("POST", "tenants", null, tenant("b", uuid()), NOW);
        change("POST", "tenants", null, tenant("c", uuid()).put("planId", "plus"), NOW);
        var c = space("c");
        var limited = plan("basic");
        limited.putArray("features").add("dictionaries");
        change("PUT", "plans", "basic", limited, NOW);
        assertThat(space("a").revision()).isEqualTo(2);
        assertThat(space("b").revision()).isEqualTo(2);
        assertThat(space("c")).isSameAs(c);
        var b = space("b");
        change("PUT", "tenants", "a", tenant("a", admin).put("planId", "plus"), NOW);
        assertThat(space("a").revision()).isEqualTo(3);
        assertThat(space("b")).isSameAs(b);
        change("PUT", "plans", "basic", limited.put("enabled", false), NOW);
        assertThat(space("a").revision()).isEqualTo(3);
        assertThat(space("b").revision()).isEqualTo(3);
    }

    @Test
    void maximumIncludesAdministratorAndDisabledMembersEvenWhenDowngrading() {
        create();
        change("POST", "plans", null, plan("solo").put("maxUsers", 1), NOW);
        state = state.withSpace("a", addMember(space("a"), uuid()));
        TenantCenter.validate(root());
        var before = state;
        rejects(409, () -> change("PUT", "plans", "basic", plan("basic").put("maxUsers", 1), NOW));
        rejects(409, () -> change("PUT", "tenants", "a", tenant("a", admin).put("planId", "solo"), NOW));
        rejects(409, () -> TenantCenter.validate(root().withTenancy(
                state.withSpace("a", addMember(space("a"), uuid())))));
        assertThat(state).isSameAs(before);
    }

    @Test
    void expiryIsExclusiveAndExpiredTenantMayBeDisabledAndRenewed() {
        create();
        Tenant original = state.tenants().get(0);
        var basic = state.plan("basic");
        assertThat(original.active(basic, END.minusNanos(1))).isTrue();
        assertThat(original.active(basic, END)).isFalse();
        rejects(422, () -> change("PUT", "tenants", "a", tenant("a", admin).put("name", "新名称"), END));
        change("PUT", "tenants", "a", tenant("a", admin).put("enabled", false), END);
        assertThat(state.tenants().get(0).active(basic, NOW)).isFalse();
        rejects(422, () -> change("PUT", "tenants", "a", tenant("a", admin), END));
        change("PUT", "tenants", "a", tenant("a", admin).put("expiresAt", END.plusSeconds(1).toString()), END);
        assertThat(state.tenants().get(0).active(basic, END)).isTrue();
        assertThat(space("a").revision()).isEqualTo(3);
    }

    @Test
    void disabledPlanBlocksAssignmentsButKeepsExistingBindingsForRenewal() {
        create();
        change("POST", "plans", null, plan("other"), NOW);
        assertThat(state.tenants().get(0).active(state.plan("other"), NOW)).isFalse();
        change("PUT", "plans", "basic", plan("basic").put("enabled", false), NOW);
        assertThat(state.tenants().get(0).active(state.plan("basic"), NOW)).isFalse();
        rejects(409, () -> change("POST", "tenants", null, tenant("b", uuid()), NOW));
        change("PUT", "tenants", "a", tenant("a", admin).put("expiresAt", END.plusSeconds(1).toString()), NOW);
        change("PUT", "tenants", "a", tenant("a", admin).put("enabled", false), NOW);
        rejects(409, () -> change("PUT", "tenants", "a", tenant("a", admin), NOW));
        change("PUT", "tenants", "a", tenant("a", admin).put("planId", "other"), NOW);
        rejects(409, () -> change("PUT", "tenants", "a", tenant("a", admin), NOW));
    }

    @Test
    void deleteRequiresDisabledUnusedRecordsAndNoResidualSettings() {
        create();
        rejects(409, () -> change("DELETE", "plans", "basic", null, NOW));
        rejects(409, () -> change("DELETE", "tenants", "a", null, NOW));
        change("PUT", "plans", "basic", plan("basic").put("enabled", false), NOW);
        rejects(409, () -> change("DELETE", "plans", "basic", null, NOW));
        change("PUT", "tenants", "a", tenant("a", admin).put("enabled", false), NOW);
        var empty = state;
        state = state.withSpace("a", addMember(space("a"), uuid()));
        rejects(409, () -> change("DELETE", "tenants", "a", null, NOW));
        ObjectNode edited = JSON.valueToTree(empty.spaces().get("a"));
        ((ObjectNode) edited.get("settings")).put("title", "独立空间");
        state = state.withSpace("a", SystemService.parse(edited, SystemState.class));
        rejects(409, () -> change("DELETE", "tenants", "a", null, NOW));
        state = empty;
        change("DELETE", "tenants", "a", null, NOW);
        change("DELETE", "plans", "basic", null, NOW);
        assertThat(state).isEqualTo(State.empty());
    }

    @Test
    void restoredStateRejectsOrphansOwnerChangesAndNestedTenancy() {
        create();
        rejects(422, () -> TenantCenter.validate(root().withTenancy(new State(state.plans(), state.tenants(), Map.of()))));
        rejects(422, () -> TenantCenter.validate(root().withTenancy(new State(state.plans(), List.of(), state.spaces()))));
        rejects(422, () -> TenantCenter.validate(root().withTenancy(state.withSpace("a", SystemState.initial(uuid())))));
        rejects(422, () -> TenantCenter.validate(root().withTenancy(state.withSpace("a", space("a").withTenancy(state)))));
        rejects(409, () -> TenantCenter.validate(root().withTenancy(new State(List.of(), state.tenants(), state.spaces()))));
        rejects(404, () -> state.withSpace("other", space("a")));
    }

    @Test
    void validatesPlanFeatureAllowlistAndBounds() {
        for (var bad : List.of(plan("X"), plan("p").put("maxUsers", 0), plan("p").put("maxUsers", 257),
                plan("p").put("description", "测".repeat(201)), plan("p").put("maxUsers", "2"),
                plan("p").put("enabled", 1), plan("p").put("extra", true), plan("p").put("name", " 错误"))) {
            rejects(422, () -> change("POST", "plans", null, bad, NOW));
        }
        for (var features : List.of(List.<String>of(), List.of("plans"), List.of("sms", "sms"))) {
            var bad = plan("p");
            bad.set("features", JSON.valueToTree(features));
            rejects(422, () -> change("POST", "plans", null, bad, NOW));
        }
        change("POST", "plans", null, plan("basic").put("maxUsers", 256), NOW);
        rejects(409, () -> change("POST", "plans", null, plan("other").put("name", "Ｂａｓｉｃ"), NOW));
        rejects(422, () -> change("PUT", "plans", "basic", plan("other"), NOW));
    }

    @Test
    void validatesTenantInputAndImmutableIdentity() {
        create();
        for (var bad : List.of(tenant("bad/id", uuid()), tenant("b", "0000000A-1000-1000-1000-100000000000"),
                tenant("b", "no-uuid"), tenant("b", uuid()).put("expiresAt", "2027-02-30T00:00:00Z"),
                tenant("b", uuid()).put("expiresAt", "2027-03-01T08:00:00+08:00"),
                tenant("b", uuid()).put("expiresAt", NOW.toString()), tenant("b", uuid()).put("members", 22),
                tenant("b", uuid()).put("contact", "张\n三"), tenant("b", uuid()).put("phone", "+123-123"))) {
            rejects(422, () -> change("POST", "tenants", null, bad, NOW));
        }
        rejects(422, () -> change("PUT", "tenants", "a", tenant("a", uuid()), NOW));
        rejects(422, () -> change("PUT", "tenants", "a", tenant("b", admin), NOW));
        rejects(409, () -> change("POST", "tenants", null, tenant("b", uuid()).put("name", "A"), NOW));
        rejects(409, () -> change("POST", "tenants", null, tenant("b", uuid()).put("planId", "none"), NOW));
        rejects(404, () -> change("DELETE", "tenants", "unknown", null, NOW));
        rejects(404, () -> change("DELETE", "plans", "basic", plan("basic").put("enabled", false), NOW));
        rejects(404, () -> change("POST", "spaces", null, tenant("c", uuid()), NOW));
    }

    @Test
    void limitsPlansAndTenantsIndependently() {
        create();
        for (int i = 1; i < 32; i++) {
            change("POST", "plans", null, plan("p" + i), NOW);
            change("POST", "tenants", null, tenant("t" + i, uuid()), NOW);
        }
        rejects(422, () -> change("POST", "plans", null, plan("extra"), NOW));
        rejects(422, () -> change("POST", "tenants", null, tenant("extra", uuid()), NOW));
        TenantCenter.validate(root());
    }

    private static String uuid() {
        return UUID.randomUUID().toString();
    }

    private SystemState root() {
        return SystemState.initial(platform).withTenancy(state);
    }

    private SystemState space(String id) {
        return state.spaces().get(id);
    }

    private void create() {
        change("POST", "plans", null, plan("basic"), NOW);
        change("POST", "tenants", null, tenant("a", admin), NOW);
    }

    private void change(String method, String section, String id, ObjectNode input, Instant now) {
        state = TenantCenter.change(state, method, section, id, input, now);
    }

    private static ObjectNode plan(String id) {
        var plan = JSON.createObjectNode().put("id", id).put("name", id).put("description", "")
                .put("enabled", true).put("maxUsers", 2);
        plan.putArray("features").add("organization").add("tasks");
        return plan;
    }

    private static ObjectNode tenant(String id, String admin) {
        return JSON.createObjectNode().put("id", id).put("name", id).put("adminId", admin).put("planId", "basic")
                .put("contact", "测试员").put("phone", "+1234567890").put("enabled", true)
                .put("expiresAt", END.toString());
    }

    private static SystemState addMember(SystemState space, String subject) {
        ObjectNode tree = JSON.valueToTree(space);
        tree.withArray("users").addObject().put("id", subject).put("name", "成员").put("departmentId", "")
                .put("enabled", false).putArray("roleIds");
        return SystemService.parse(tree, SystemState.class);
    }

    private static void rejects(int status, ThrowingCallable action) {
        assertThatThrownBy(action).isInstanceOfSatisfying(SystemFailure.class,
                error -> assertThat(error.status).isEqualTo(status));
    }
}
