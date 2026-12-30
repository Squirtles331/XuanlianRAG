package com.industrialai.kb.system;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

import java.util.List;
import java.util.UUID;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ObjectNode;
import com.industrialai.kb.system.SmsLogCenter.State;
import org.assertj.core.api.ThrowableAssert.ThrowingCallable;
import org.junit.jupiter.api.Test;

/** 使用合成尾号与本地引用，覆盖离线记录导入、重载、时间关系和原子删除。 */
class SmsLogCenterTest {
    private static final ObjectMapper JSON = new ObjectMapper();
    private State state = State.empty();

    @Test
    void acceptsReceiptsBeforeSubmissionsAndSeparatesProviderNamespaces() {
        append(event(1));
        append(event(1).put("provider", "TENCENT"), sent(1));
        assertThat(state.rows()).hasSize(3).allSatisfy(row -> {
            assertThat(row.source()).isEqualTo("IMPORT");
            assertThat(row.toString()).doesNotContain("1234", "SMS-", row.id());
        });
        assertThat(state.rows()).extracting(SmsLogCenter.Entry::id).doesNotHaveDuplicates();
        var restored = SystemService.parse(JSON.valueToTree(state), State.class);
        SmsLogCenter.validate(restored);
        assertThat(restored).isEqualTo(state);
        assertThatThrownBy(() -> restored.rows().clear()).isInstanceOf(UnsupportedOperationException.class);
    }

    @Test
    void rejectsExtraFieldsRawNumbersAndNonCanonicalReferencesWithoutEchoingThem() {
        for (String key : List.of("id", "source", "body", "secret", "template", "recipient", "reference")) {
            rejects(422, () -> append(event(1).put(key, "private-value")));
        }
        for (String value : List.of("00000000000", "000****0000", "*******00001", "*******00xx", "*******0000\n")) {
            rejects(422, () -> append(event(1).put("recipient", value)));
        }
        for (String value : List.of("SMS-10000000000", "SMS-0000000a", "00000000", "=1+1", "SMS-0000000 ")) {
            rejects(422, () -> append(event(1).put("reference", value)));
        }
        rejects(422, () -> append(event(1).put("provider", "LOCAL")));
        rejects(422, () -> append(event(1).putNull("recipient")));
        rejects(422, () -> append(event(1).put("reference", 1234)));
        assertThat(state.rows()).isEmpty();
    }

    @Test
    void validatesTimestampAndStatusAgainstExplicitEnumerations() {
        for (String value : List.of("2026-02-29T00:00:00Z", "2026-01-01T24:00:00Z",
                "2026-01-01T00:00:60Z", "2026-01-01T00:00:00+08:00", "2026-01-01", "2026-01-01T00:00:00.0Z")) {
            rejects(422, () -> append(event(1).put("eventAt", value)));
        }
        rejects(422, () -> append(event(1).put("reason", "UNKNOWN")));
        rejects(422, () -> append(event(1).put("status", "FAILED")));
        rejects(422, () -> append(event(1).put("status", "PENDING")));
        rejects(422, () -> append(event(1).put("status", "FAILED").put("reason", "arbitrary")));
        append(event(1).put("status", "FAILED").put("reason", "INVALID_NUMBER"));
        assertThat(state.rows().get(0).reason()).isEqualTo("INVALID_NUMBER");
    }

    @Test
    void rejectsDuplicateOrConflictingRowsWithoutPartiallyAppendingValidOnes() {
        rejects(409, () -> append(sent(1), sent(1)));
        rejects(409, () -> append(sent(1).put("recipient", "*******1111"), event(1)));
        rejects(409, () -> append(event(1), sent(1).put("eventAt", "2026-01-01T02:00:00Z")));
        assertThat(state.rows()).isEmpty();
        append(event(1));
        var previous = state;
        rejects(409, () -> append(event(2), event(1)));
        rejects(409, () -> append(event(1).put("status", "FAILED").put("reason", "EXPIRED")));
        rejects(422, () -> append(event(3), event(4).put("status", "PREVIEW")));
        assertThat(state).isSameAs(previous);
    }

    @Test
    void rejectsForgedIdentifiersAndOriginsOnReload() {
        append(event(1));
        var data = (ObjectNode) JSON.valueToTree(state.rows().get(0));
        for (String key : List.of("source", "id", "reason")) {
            var tampered = SystemService.parse(data.deepCopy().put(key, "forged"), SmsLogCenter.Entry.class);
            rejects(422, () -> SmsLogCenter.validate(new State(List.of(tampered))));
        }
        var other = SystemService.parse(data.deepCopy().put("reference", "SMS-00000002"), SmsLogCenter.Entry.class);
        rejects(422, () -> SmsLogCenter.validate(new State(List.of(state.rows().get(0), other))));
    }

    @Test
    void limitsBatchAndTotalSizeAndNeverSilentlyEvictsExistingEvents() {
        rejects(422, () -> append());
        rejects(422, () -> batch(0, 101));
        for (int i = 0; i < 5; i++) {
            batch(i * 100, 100);
        }
        rejects(409, () -> append(event(501)));
        assertThat(state.rows()).hasSize(500);
        assertThat(state.rows().get(0).reference()).isEqualTo("SMS-00000000");
    }

    @Test
    void removesOnlyKnownIdsFromThisSpaceAndValidatesWholeSelectionBeforeDeletion() {
        append(event(1), sent(1), event(2));
        String a = state.rows().get(0).id();
        String b = state.rows().get(1).id();
        String unknown = UUID.randomUUID().toString();
        rejects(404, () -> remove(a, unknown));
        rejects(422, () -> remove(a, a));
        rejects(422, () -> remove("invalid"));
        rejects(422, () -> remove());
        rejects(404, () -> SmsLogCenter.change(state, "DELETE", unknown, null));
        assertThat(state.rows()).hasSize(3);
        remove(a, b);
        assertThat(state.rows()).hasSize(1);
        assertThat(SmsLogCenter.change(state, "DELETE", state.rows().get(0).id(), null).rows()).isEmpty();
    }

    @Test
    void rejectsUnrecognizedOperationsAndMixedBatches() {
        var data = JSON.createObjectNode();
        data.putArray("rows").add(event(1));
        data.putArray("deleteIds").add(UUID.randomUUID().toString());
        rejects(422, () -> SmsLogCenter.change(state, "POST", null, data));
        rejects(422, () -> SmsLogCenter.change(state, "POST", null, JSON.createObjectNode().put("other", 1)));
        rejects(404, () -> SmsLogCenter.change(state, "DELETE", null, null));
        rejects(404, () -> SmsLogCenter.change(state, "POST", "abc", data));
        rejects(404, () -> SmsLogCenter.change(state, "PUT", "abc", data));
    }

    private static ObjectNode event(int value) {
        return JSON.createObjectNode().put("provider", "ALIYUN")
                .put("reference", "SMS-" + Integer.toString(100000000 + value).substring(1))
                .put("recipient", "*******1234").put("status", "DELIVERED")
                .put("reason", "NONE").put("eventAt", "2026-01-01T01:00:00Z");
    }

    private static ObjectNode sent(int value) {
        return event(value).put("status", "SENT").put("eventAt", "2026-01-01T00:00:00Z");
    }

    private void batch(int offset, int count) {
        var rows = new ObjectNode[count];
        for (int i = 0; i < count; i++) {
            rows[i] = event(i + offset);
        }
        append(rows);
    }

    private void append(ObjectNode... events) {
        var body = JSON.createObjectNode();
        var items = body.putArray("rows");
        for (ObjectNode row : events) {
            items.add(row);
        }
        state = SmsLogCenter.change(state, "POST", null, body);
    }

    private void remove(String... ids) {
        var body = JSON.createObjectNode();
        var items = body.putArray("deleteIds");
        for (String id : ids) {
            items.add(id);
        }
        state = SmsLogCenter.change(state, "POST", null, body);
    }

    private static void rejects(int status, ThrowingCallable action) {
        assertThatThrownBy(action).isInstanceOfSatisfying(SystemFailure.class, failure -> {
            assertThat(failure.status).isEqualTo(status);
            assertThat(failure.getMessage()).doesNotContain("private-value", "00000000000");
        });
    }
}
