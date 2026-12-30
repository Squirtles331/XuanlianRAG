package com.industrialai.kb.system;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

import java.time.Instant;
import java.util.List;
import java.util.UUID;
import java.util.stream.IntStream;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ObjectNode;
import com.industrialai.kb.system.NoticeCenter.Message;
import com.industrialai.kb.system.NoticeCenter.Notice;
import com.industrialai.kb.system.NoticeCenter.Receipt;
import com.industrialai.kb.system.NoticeCenter.State;
import com.industrialai.kb.system.NoticeCenter.View;
import org.assertj.core.api.ThrowableAssert.ThrowingCallable;
import org.junit.jupiter.api.Test;

/** 使用虚构主体、固定时刻和真实 JSON 映射验证管理端与个人端之间的投递边界。 */
class NoticeCenterTest {

    private static final ObjectMapper JSON = new ObjectMapper();
    private static final String ADMIN = UUID.randomUUID().toString();
    private static final String A = UUID.randomUUID().toString();
    private static final String B = UUID.randomUUID().toString();
    private static final Instant NOW = Instant.parse("2026-01-01T00:00:00Z");
    private static final Instant LATER = NOW.plusSeconds(30);
    private static final ObjectNode EMPTY = JSON.createObjectNode();
    private final SystemState system = withUsers();
    private State data = NoticeCenter.initial();

    private static SystemState withUsers() {
        ObjectNode snapshot = JSON.valueToTree(SystemState.initial(ADMIN));
        for (String user : List.of(A, B)) {
            snapshot.withArray("users").addObject().put("id", user).put("name", "虚构用户")
                    .put("departmentId", "").put("enabled", true).putArray("roleIds");
        }
        return SystemService.parse(snapshot, SystemState.class);
    }

    private static ObjectNode form(String title, String... targets) {
        ObjectNode value = JSON.createObjectNode().put("title", title).put("content", "虚构正文\n第二行")
                .put("published", true).put("publishAt", "").put("pinned", false)
                .put("popup", false).put("allUsers", targets.length == 0);
        value.putArray("userIds");
        for (String target : targets) {
            value.withArray("userIds").add(target);
        }
        return value;
    }

    private void call(String subject, String method, String section, String id, JsonNode input) {
        data = NoticeCenter.change(data, system, subject, subject.equals(ADMIN), method, section, id, input, NOW);
    }

    private String create(ObjectNode body) {
        call(ADMIN, "POST", "notices", null, body);
        return data.notices().get(0).id();
    }

    private View view(String subject) {
        return NoticeCenter.view(data, subject, ADMIN.equals(subject), NOW);
    }

    private static void reject(int status, ThrowingCallable action) {
        assertThatThrownBy(action).isInstanceOfSatisfying(SystemFailure.class,
                failure -> assertThat(failure.status).isEqualTo(status));
    }

    @Test
    void draftsPublicationWithdrawalAndDeletionHaveSeparateEffects() {
        ObjectNode body = form("草稿").put("published", false);
        String id = create(body);
        assertThat(view(ADMIN).notices()).hasSize(1);
        assertThat(view(ADMIN).inbox()).isEmpty();
        assertThat(view(A).notices()).isEmpty();
        assertThat(view(A).inbox()).isEmpty();
        reject(404, () -> call(A, "PUT", "inbox", id, EMPTY));

        call(ADMIN, "PUT", "notices", id, body.put("published", true));
        assertThat(view(A).unread()).isOne();
        assertThat(view(A).inbox().get(0).publishAt()).isEqualTo(NOW.toString());
        call(A, "PUT", "inbox", id, EMPTY);
        assertThat(view(A).unread()).isZero();
        call(ADMIN, "PUT", "notices", id, body.put("published", false));
        assertThat(view(A).inbox()).isEmpty();
        assertThat(data.receipts()).isEmpty();
        reject(404, () -> call(A, "DELETE", "inbox", id, null));
        call(ADMIN, "PUT", "notices", id, body.put("published", true));
        assertThat(view(A).unread()).isOne();
        call(ADMIN, "DELETE", "notices", id, null);
        assertThat(data).isEqualTo(NoticeCenter.initial());
        reject(404, () -> call(ADMIN, "DELETE", "notices", id, null));
    }

    @Test
    void schedulesAreInclusiveAndMarkAllOnlyConsumesCurrentlyVisibleMessages() {
        String pinned = create(form("置顶").put("pinned", true).put("popup", true));
        String plain = create(form("普通"));
        String scheduled = create(form("未来").put("publishAt", LATER.toString()));
        call(A, "PUT", "inbox", null, EMPTY);
        reject(404, () -> call(A, "PUT", "inbox", scheduled, EMPTY));
        assertThat(NoticeCenter.view(data, A, false, LATER.minusNanos(1)).unread()).isZero();
        View after = NoticeCenter.view(data, A, false, LATER);
        assertThat(after.unread()).isOne();
        assertThat(after.inbox()).extracting(Message::id).containsExactly(pinned, scheduled, plain);
        assertThat(after.inbox()).extracting(Message::read).containsExactly(true, false, true);
        assertThat(after.inbox().get(0).popup()).isTrue();
        assertThat(NoticeCenter.view(data, B, false, LATER).unread()).isEqualTo(3);
    }

    @Test
    void nonAdminCannotManageOrSeeTargetsAndCannotUseOthersMessageIds() throws Exception {
        String id = create(form("仅限甲", A));
        assertThat(view(B).inbox()).isEmpty();
        assertThat(view(ADMIN).inbox()).isEmpty();
        String payload = JSON.writeValueAsString(view(A));
        assertThat(payload).contains("仅限甲").doesNotContain(A, B, ADMIN, "userIds", "receipts", "allUsers");
        assertThat(JSON.writeValueAsString(view(B))).doesNotContain("仅限甲", "虚构正文", id);
        reject(403, () -> call(A, "POST", "notices", null, form("越权")));
        reject(403, () -> call(A, "PUT", "notices", id, form("越权")));
        reject(403, () -> call(A, "DELETE", "notices", id, null));
        reject(403, () -> NoticeCenter.change(data, system, A, true, "DELETE", "notices", id, null, NOW));
        reject(404, () -> call(B, "PUT", "inbox", id, EMPTY));
        reject(404, () -> call(B, "DELETE", "inbox", id, null));
        reject(422, () -> call(A, "PUT", "inbox", id, EMPTY.deepCopy().put("subject", B)));
        assertThat(view(A).unread()).isOne();
        assertThat(data.toString()).doesNotContain("仅限甲", "虚构正文", A);
        assertThat(view(A).toString()).doesNotContain("仅限甲", "虚构正文", A);
    }

    @Test
    void personalReceiptsSurviveReloadWithoutAffectingOtherPeople() throws Exception {
        String id = create(form("个人阅读"));
        call(A, "PUT", "inbox", id, EMPTY);
        call(A, "PUT", "inbox", id, EMPTY);
        assertThat(data.receipts()).hasSize(1);
        call(A, "DELETE", "inbox", id, null);
        call(A, "PUT", "inbox", null, EMPTY);
        State restored = JSON.readValue(JSON.writeValueAsBytes(data), State.class);
        NoticeCenter.validate(restored, system);
        assertThat(restored).isEqualTo(data);
        assertThat(NoticeCenter.view(restored, A, false, NOW).inbox()).isEmpty();
        assertThat(NoticeCenter.view(restored, B, false, NOW).unread()).isOne();
        reject(404, () -> call(A, "PUT", "inbox", id, EMPTY));
        reject(422, () -> call(A, "DELETE", "inbox", null, null));
        assertThat(data.receipts()).hasSize(1);
    }

    @Test
    void previousReceiptsDoNotGrantFutureAccessOrConfirmChangedContent() {
        String id = create(form("初版"));
        call(A, "PUT", "inbox", id, EMPTY);
        call(B, "PUT", "inbox", id, EMPTY);
        call(ADMIN, "PUT", "notices", id, form("初版", A).put("pinned", true));
        assertThat(view(B).inbox()).isEmpty();
        assertThat(view(A).unread()).isZero();
        assertThat(data.receipts()).extracting(Receipt::subject).containsExactly(A);
        call(ADMIN, "PUT", "notices", id, form("初版", A).put("content", "虚构修订"));
        assertThat(view(A).unread()).isOne();
        assertThat(view(A).inbox().get(0).content()).isEqualTo("虚构修订");
        call(A, "PUT", "inbox", id, EMPTY);
        call(ADMIN, "PUT", "notices", id, form("新版本", A).put("publishAt", LATER.toString()));
        assertThat(data.receipts()).isEmpty();
        assertThat(view(A).inbox()).isEmpty();
    }

    @Test
    void deletingAndRecreatingUserDoesNotRestoreTargetedMessages() {
        String privateId = create(form("仅甲", A));
        String sharedId = create(form("共享", A, B));
        call(A, "PUT", "inbox", null, EMPTY);
        data = NoticeCenter.removeUser(data, A);
        NoticeCenter.validate(data, system);
        assertThat(view(A).inbox()).isEmpty();
        assertThat(view(B).inbox()).extracting(Message::id).containsExactly(sharedId);
        assertThat(data.receipts()).isEmpty();
        Notice saved = data.notices().stream().filter(n -> n.id().equals(privateId)).findFirst().orElseThrow();
        assertThat(saved.published()).isFalse();
        assertThat(saved.allUsers()).isFalse();
        assertThat(saved.userIds()).isEmpty();
        data = NoticeCenter.removeUser(data, B);
        NoticeCenter.validate(data, SystemState.initial(ADMIN));
        assertThat(view(B).inbox()).isEmpty();
    }

    @Test
    void rejectsMalformedFieldsRecipientsAndInvalidTimestamps() {
        reject(422, () -> create(form(" ").put("content", "合成")));
        reject(422, () -> create(form("a\nb")));
        reject(422, () -> create(form("x").put("content", "a\u0000b")));
        reject(422, () -> create(form("x").put("content", "x".repeat(4001))));
        reject(422, () -> create(form("x").put("popup", 1)));
        reject(422, () -> create(form("x").put("extra", true)));
        reject(422, () -> create(form("x").putNull("pinned")));
        reject(422, () -> create(form("x", A, A)));
        reject(422, () -> create(form("x", A).put("allUsers", true)));
        reject(422, () -> create(form("x").put("allUsers", false)));
        reject(409, () -> create(form("x", UUID.randomUUID().toString())));
        reject(409, () -> create(form("x", ADMIN)));
        for (String timestamp : List.of("xx", "2026-02-30T00:00:00Z", "2026-01-01T00:00:00+00:00")) {
            reject(422, () -> create(form("x").put("publishAt", timestamp)));
        }
        assertThat(data.notices()).isEmpty();
        create(form("工".repeat(100)).put("content", "🛠".repeat(4000)));
    }

    @Test
    void refusesInconsistentStoredReceiptsAndCapsAnnouncementCount() {
        String id = create(form("甲的公告", A));
        Receipt read = new Receipt(A, id, false);
        for (List<Receipt> bad : List.of(List.of(read, read), List.of(new Receipt(B, id, false)),
                List.of(new Receipt(A, UUID.randomUUID().toString(), false)))) {
            reject(422, () -> NoticeCenter.validate(new State(data.notices(), bad), system));
        }
        List<Notice> rows = IntStream.range(0, 128).mapToObj(i -> new Notice(UUID.randomUUID().toString(),
                "合成公告", "合成正文", true, List.of(), true, NOW.toString(), false, false)).toList();
        data = new State(rows, List.of());
        NoticeCenter.validate(data, system);
        reject(422, () -> create(form("超限公告")));
        assertThat(data.notices()).hasSize(128);
    }
}
