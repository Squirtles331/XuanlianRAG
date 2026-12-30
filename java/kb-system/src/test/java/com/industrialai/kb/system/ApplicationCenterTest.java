package com.industrialai.kb.system;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

import java.time.Instant;
import java.util.UUID;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ObjectNode;
import com.industrialai.kb.system.ApplicationCenter.Change;
import com.industrialai.kb.system.ApplicationCenter.Issued;
import com.industrialai.kb.system.ApplicationCenter.State;
import org.assertj.core.api.ThrowableAssert.ThrowingCallable;
import org.junit.jupiter.api.Test;

/**
 * 用临时生成的应用和虚构字典验证快照恢复、一次性签发与逐次授权。
 * 对敏感字段仅断言布尔值，避免测试报告在失败时输出生成的密钥。
 */
class ApplicationCenterTest {

    private static final ObjectMapper JSON = new ObjectMapper();
    private static final Instant NOW = Instant.parse("2026-12-30T10:00:00Z");
    private static final Instant END = NOW.plusSeconds(3600);
    private SystemState state = SystemState.initial(UUID.randomUUID().toString());

    @Test
    void persistsOnlyDigestAndNeverReturnsItInTheAdminList() {
        Change created = change("POST", null, form());
        Issued issued = created.issued();
        var record = created.state().items().get(0);
        assertThat(issued.accessKey().length()).isEqualTo(24);
        assertThat(issued.secretKey().length()).isEqualTo(43);
        assertThat(record.secretDigest().length()).isEqualTo(64);
        assertThat(record.application().accessKey().equals(issued.accessKey())).isTrue();
        String persisted = JSON.valueToTree(state).toString();
        String projected = JSON.valueToTree(ApplicationCenter.view(state.applications())).toString();
        assertThat(persisted.contains(issued.secretKey()) || persisted.contains("secretKey")).isFalse();
        assertThat(persisted.contains(record.secretDigest())).isTrue();
        assertThat(projected.contains(record.secretDigest()) || projected.contains(issued.secretKey())).isFalse();
        assertThat(created.toString().contains(issued.secretKey()) || created.toString().contains(issued.accessKey())
                || created.toString().contains(record.secretDigest())).isFalse();
        authorize(issued, null, END.minusNanos(1));
        rejects(401, () -> authorize(issued, null, END));
        rejects(401, () -> ApplicationCenter.authorize(state, null, issued.secretKey(), null, NOW));
        rejects(401, () -> ApplicationCenter.authorize(state, issued.accessKey(), "", null, NOW));
        rejects(403, () -> authorize(issued, "status", NOW));
    }

    @Test
    void editsDisableRotateAndDeleteTakeEffectImmediately() {
        Issued first = change("POST", null, form()).issued();
        String id = id();
        assertThat(change("PUT", id, form().put("enabled", false)).issued()).isNull();
        rejects(401, () -> authorize(first, null, NOW));
        assertThat(change("PUT", id, form().put("name", "新看板")).issued()).isNull();
        authorize(first, null, NOW);
        Issued rotated = change("PUT", id, JSON.createObjectNode().put("action", "rotate")).issued();
        assertThat(rotated.accessKey().equals(first.accessKey())).isTrue();
        assertThat(rotated.secretKey().equals(first.secretKey())).isFalse();
        rejects(401, () -> authorize(first, null, NOW));
        authorize(rotated, null, NOW);
        Issued other = change("POST", null, form().put("name", "另一块看板")).issued();
        rejects(401, () -> ApplicationCenter.authorize(state, other.accessKey(), rotated.secretKey(), null, NOW));
        assertThat(change("DELETE", id, null).issued()).isNull();
        rejects(401, () -> authorize(rotated, null, NOW));
        authorize(other, null, NOW);
        rejects(404, () -> change("DELETE", id, null));
    }

    @Test
    void checksScopesAndDictionaryStateOnEveryRequestAndProtectsReferences() {
        dictionaries(true);
        ObjectNode read = form();
        read.putArray("scopes").add("dictionaries");
        read.putArray("dictionaryIds").add("line");
        Issued issued = change("POST", null, read).issued();
        authorize(issued, "line", NOW);
        rejects(403, () -> authorize(issued, null, NOW));
        rejects(403, () -> authorize(issued, "plant", NOW));
        dictionaries(false);
        ApplicationCenter.validate(state.applications(), state);
        rejects(403, () -> authorize(issued, "line", NOW));
        rejects(422, () -> change("POST", null, read.deepCopy().put("name", "另一块看板")));
        rejects(409, () -> ApplicationCenter.validate(state.applications(), SystemState.initial(state.owner())));
        dictionaries(true);
        authorize(issued, "line", NOW);
        change("PUT", id(), form());
        ApplicationCenter.validate(state.applications(), SystemState.initial(state.owner()));
        rejects(403, () -> authorize(issued, "line", NOW));
        authorize(issued, null, NOW);
    }

    @Test
    void rejectsUnknownFieldsMalformedScopeSetsAndExpiredGrantsWithoutChangingState() {
        dictionaries(true);
        rejects(422, () -> change("POST", null, form().put("accessKey", "manual")));
        rejects(422, () -> change("POST", null, form().put("enabled", "true")));
        rejects(422, () -> change("POST", null, form().put("name", " ")));
        rejects(422, () -> change("POST", null, form().put("expiresAt", NOW.toString())));
        rejects(422, () -> change("POST", null, form().put("expiresAt", "2027-02-30")));
        for (String scope : new String[] {"users", "status", "dictionaries"}) {
            ObjectNode malformed = form();
            malformed.withArray("scopes").add(scope);
            rejects(422, () -> change("POST", null, malformed));
        }
        ObjectNode malformed = form();
        malformed.withArray("dictionaryIds").add("line");
        rejects(422, () -> change("POST", null, malformed));
        malformed.withArray("scopes").add("dictionaries");
        malformed.withArray("dictionaryIds").add("line");
        rejects(422, () -> change("POST", null, malformed));
        assertThat(state.applications().items()).isEmpty();
        Issued issued = change("POST", null, form()).issued();
        rejects(409, () -> change("POST", null, form()));
        rejects(422, () -> change("PUT", id(), form().put("action", "rotate")));
        rejects(422, () -> ApplicationCenter.change(state, "PUT", id(),
                JSON.createObjectNode().put("action", "rotate"), END));
        authorize(issued, null, NOW);
    }

    @Test
    void rejectsCorruptDigestInRestoredSnapshot() {
        State valid = change("POST", null, form()).state();
        ObjectNode tree = JSON.valueToTree(valid);
        ((ObjectNode) tree.at("/items/0")).put("secretDigest", "invalid");
        State corrupt = SystemService.parse(tree, State.class);
        rejects(422, () -> ApplicationCenter.validate(corrupt, state));
    }

    private static ObjectNode form() {
        ObjectNode form = JSON.createObjectNode().put("name", "车间看板").put("enabled", true)
                .put("expiresAt", END.toString());
        form.putArray("scopes").add("status");
        form.putArray("dictionaryIds");
        return form;
    }

    private void dictionaries(boolean enabled) {
        ObjectNode tree = JSON.valueToTree(state);
        var rows = tree.putArray("dictionaries");
        rows.addObject().put("id", "line").put("name", "产线").put("enabled", enabled).putArray("items");
        rows.addObject().put("id", "plant").put("name", "厂区").put("enabled", true).putArray("items");
        state = SystemService.parse(tree, SystemState.class);
    }

    private Change change(String method, String id, ObjectNode input) {
        Change result = ApplicationCenter.change(state, method, id, input, NOW);
        ObjectNode tree = JSON.valueToTree(state);
        tree.set("applications", JSON.valueToTree(result.state()));
        state = SystemService.parse(tree, SystemState.class);
        ApplicationCenter.validate(state.applications(), state);
        return result;
    }

    private String id() {
        return ApplicationCenter.view(state.applications()).items().get(0).id();
    }

    private void authorize(Issued issued, String dictionary, Instant time) {
        ApplicationCenter.authorize(state, issued.accessKey(), issued.secretKey(), dictionary, time);
    }

    private static void rejects(int status, ThrowingCallable call) {
        assertThatThrownBy(call).isInstanceOfSatisfying(SystemFailure.class,
                failure -> assertThat(failure.status).isEqualTo(status));
    }
}
