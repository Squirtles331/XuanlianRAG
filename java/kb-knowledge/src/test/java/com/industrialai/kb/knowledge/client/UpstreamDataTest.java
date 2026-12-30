package com.industrialai.kb.knowledge.client;

import static com.industrialai.kb.knowledge.enums.KbOperation.ASK_QUESTION;
import static com.industrialai.kb.knowledge.enums.KbOperation.GET_SETTINGS;
import static com.industrialai.kb.knowledge.enums.KbOperation.GET_SPACE;
import static com.industrialai.kb.knowledge.enums.KbOperation.LIST_SESSIONS;
import static com.industrialai.kb.knowledge.enums.KbOperation.SAVE_SETTINGS;
import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

import java.util.List;
import java.util.UUID;
import java.util.function.Consumer;
import java.util.stream.Stream;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ObjectNode;
import com.industrialai.kb.knowledge.enums.KbOperation;
import com.industrialai.kb.knowledge.exception.KbFailure;
import com.industrialai.kb.knowledge.model.req.KbRequest;
import com.industrialai.kb.knowledge.model.resp.SpaceResp;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.Arguments;
import org.junit.jupiter.params.provider.EnumSource;
import org.junit.jupiter.params.provider.MethodSource;
import org.junit.jupiter.params.provider.ValueSource;

class UpstreamDataTest {

    private static final ObjectMapper JSON = new ObjectMapper();

    private static final UUID KB = UUID.fromString("10000000-0000-4000-8000-000000000001");
    private static final UUID SESSION = UUID.fromString("10000000-0000-4000-8000-000000000002");
    private static final UUID MESSAGE = UUID.fromString("10000000-0000-4000-8000-000000000003");
    private static final UUID DOCUMENT = UUID.fromString("10000000-0000-4000-8000-000000000004");
    private static final UUID CHUNK = UUID.fromString("10000000-0000-4000-8000-000000000005");
    private static final UUID KEY = UUID.fromString("10000000-0000-4000-8000-000000000006");
    private static final String CREATED_AT = "2026-12-26T05:00:00Z";
    private static final String QUESTION = "合成问题";
    private static final KbRequest READ = new KbRequest(KB, null, null, 20, null, null);
    private static final KbRequest ASK = new KbRequest(KB, SESSION, null, 20, KEY,
            JSON.createObjectNode().put("question", QUESTION));
    private static final KbRequest SAVE = new KbRequest(KB, null, null, 20, null,
            JSON.createObjectNode().put("topK", 2).put("expectedRevision", 8));

    @ParameterizedTest(name = "{0}")
    @MethodSource("invalidSuccessBodies")
    void rejectsOneContractViolationInAnOtherwiseValidSuccessBody(String scenario, KbOperation operation,
            KbRequest request, ObjectNode control, ObjectNode malformed) {
        assertThat(UpstreamData.verify(operation, request, control)).as(scenario).isNotNull();
        assertThatThrownBy(() -> UpstreamData.verify(operation, request, malformed))
                .isInstanceOfSatisfying(KbFailure.class, failure -> {
                    assertThat(failure.code).isEqualTo(KbFailure.Code.UPSTREAM_ERROR);
                    assertThat(failure.retryAfter).isNull();
                });
    }

    @ParameterizedTest
    @ValueSource(ints = {120, 121})
    void countsSupplementaryCharactersAsCodePointsForSpaceNames(int count) {
        String name = "😀".repeat(count);
        var body = space().put("name", name);
        if (count == 120) {
            assertThat(UpstreamData.verify(GET_SPACE, READ, body))
                    .isInstanceOfSatisfying(SpaceResp.class, result -> assertThat(result.name()).isEqualTo(name));
        } else {
            assertThatThrownBy(() -> UpstreamData.verify(GET_SPACE, READ, body))
                    .isInstanceOfSatisfying(KbFailure.class,
                            failure -> assertThat(failure.code).isEqualTo(KbFailure.Code.UPSTREAM_ERROR));
        }
    }

    @ParameterizedTest
    @EnumSource(value = KbOperation.class, names = {"LIST_SESSIONS", "LIST_MESSAGES"})
    void historyUsesActualInstantsBeforeIdsAndRejectsNonAdjacentDuplicates(KbOperation operation) {
        boolean listSessions = operation == LIST_SESSIONS;
        String idField = listSessions ? "sessionId" : "messageId";
        var request = new KbRequest(KB, listSessions ? null : SESSION, null, 20, null, null);
        var row = listSessions ? firstSession(sessions()) : message();
        // 首项时间更晚但 ID 更小。后两项时间相同、精度写法不同，按 ID 倒序。
        var latest = row.deepCopy().put(idField, SESSION.toString()).put("createdAt", "2026-12-26T05:00:00.000001Z");
        var middle = row.deepCopy().put(idField, DOCUMENT.toString()).put("createdAt", "2026-12-26T05:00:00.000Z");
        var last = row.deepCopy().put(idField, MESSAGE.toString()).put("createdAt", CREATED_AT);
        var page = JSON.createObjectNode().putNull("nextCursor");
        page.putArray("items").add(latest).add(middle).add(last);
        var verified = JSON.valueToTree(UpstreamData.verify(operation, request, page));
        assertThat(verified.path("items")).extracting(item -> item.path(idField).textValue())
                .containsExactly(SESSION.toString(), DOCUMENT.toString(), MESSAGE.toString());

        var duplicate = last.deepCopy().put(idField, SESSION.toString());
        for (var items : List.of(
                JSON.createArrayNode().add(middle).add(latest),
                JSON.createArrayNode().add(latest).add(last).add(middle),
                JSON.createArrayNode().add(latest).add(middle).add(duplicate))) {
            page.set("items", items);
            assertThatThrownBy(() -> UpstreamData.verify(operation, request, page))
                    .isInstanceOfSatisfying(KbFailure.class,
                            failure -> assertThat(failure.code).isEqualTo(KbFailure.Code.UPSTREAM_ERROR));
        }
    }

    private static Stream<Arguments> invalidSuccessBodies() {
        var sessions = sessions();
        var space = space();
        var settings = settings();
        var message = message();
        return Stream.of(
                changed("page: missing items", LIST_SESSIONS, READ, sessions, body -> body.remove("items")),
                changed("page: items is an object", LIST_SESSIONS, READ, sessions, body -> body.putObject("items")),
                changed("space: missing name", GET_SPACE, READ, space, body -> body.remove("name")),
                changed("space: unpaired surrogate", GET_SPACE, READ, space, body -> body.put("name", "\uD800")),
                changed("space: unknown status", GET_SPACE, READ, space, body -> body.put("status", "OTHER")),
                changed("space: canConfigure is text", GET_SPACE, READ, space, body -> body.put("canConfigure", "false")),
                changed("space: unavailable still permits ask", GET_SPACE, READ, space, body -> body.put("status", "UNAVAILABLE")),
                changed("session: abbreviated identifier", LIST_SESSIONS, READ, sessions,
                        body -> firstSession(body).put("sessionId", "1-1-1-1-1")),
                changed("session: missing UTC timestamp", LIST_SESSIONS, READ, sessions,
                        body -> firstSession(body).remove("createdAt")),
                changed("session: timestamp without Z", LIST_SESSIONS, READ, sessions,
                        body -> firstSession(body).put("createdAt", "2026-12-26T05:00:00+00:00")),
                changed("session: impossible date", LIST_SESSIONS, READ, sessions,
                        body -> firstSession(body).put("createdAt", "2026-02-30T05:00:00Z")),
                changed("settings: fractional-number type for topK", GET_SETTINGS, READ, settings, body -> body.put("topK", 2.0)),
                changed("settings: topK above 20", GET_SETTINGS, READ, settings, body -> body.put("topK", 21)),
                changed("settings: revision is text", GET_SETTINGS, READ, settings, body -> body.put("revision", "9")),
                changed("settings: revision is zero", GET_SETTINGS, READ, settings, body -> body.put("revision", 0)),
                changed("settings write: returned topK differs", SAVE_SETTINGS, SAVE, settings, body -> body.put("topK", 3)),
                changed("settings write: revision did not advance", SAVE_SETTINGS, SAVE, settings, body -> body.put("revision", 8)),
                changed("message: mismatched session", ASK_QUESTION, ASK, message, body -> body.put("sessionId", MESSAGE.toString())),
                changed("message: unsupported answer mode", ASK_QUESTION, ASK, message, body -> body.put("answerMode", "OTHER")),
                changed("message: untrimmed question", ASK_QUESTION, ASK, message, body -> body.put("question", " " + QUESTION)),
                changed("message: different question", ASK_QUESTION, ASK, message, body -> body.put("question", "另一合成问题")),
                changed("message: answered without segments", ASK_QUESTION, ASK, message, body -> body.putArray("segments")),
                changed("message: no results with a segment", ASK_QUESTION, ASK, message,
                        body -> body.put("resultStatus", "NO_RESULTS")),
                changed("message: more segments than appliedTopK", ASK_QUESTION, ASK, message,
                        body -> body.withArray("segments").add(firstSegment(body).deepCopy())),
                changed("segment: text is a number", ASK_QUESTION, ASK, message, body -> firstSegment(body).put("text", 42)),
                changed("source: missing chunkId", ASK_QUESTION, ASK, message, body -> firstSource(body).remove("chunkId")),
                changed("source: documentVersion is fractional", ASK_QUESTION, ASK, message,
                        body -> firstSource(body).put("documentVersion", 1.5)));
    }

    private static Arguments changed(String description, KbOperation operation, KbRequest request, ObjectNode control,
            Consumer<ObjectNode> change) {
        var malformed = control.deepCopy();
        change.accept(malformed);
        return Arguments.of(description, operation, request, control, malformed);
    }

    private static ObjectNode space() {
        return JSON.createObjectNode().put("kbId", KB.toString()).put("name", "合成知识库")
                .put("status", "AVAILABLE").put("canAsk", true).put("canConfigure", false);
    }

    private static ObjectNode sessions() {
        var page = JSON.createObjectNode().putNull("nextCursor");
        page.putArray("items").addObject().put("sessionId", SESSION.toString())
                .put("kbId", KB.toString()).put("createdAt", CREATED_AT);
        return page;
    }

    private static ObjectNode settings() {
        return JSON.createObjectNode().put("kbId", KB.toString()).put("topK", 2).put("revision", 9);
    }

    private static ObjectNode message() {
        var body = JSON.createObjectNode().put("messageId", MESSAGE.toString())
                .put("sessionId", SESSION.toString()).put("kbId", KB.toString()).put("createdAt", CREATED_AT)
                .put("question", QUESTION).put("answerMode", "EXTRACTIVE").put("resultStatus", "ANSWERED")
                .put("appliedTopK", 1).put("settingsRevision", 9);
        body.putArray("segments").addObject().put("text", "合成段落").putObject("source")
                .put("documentId", DOCUMENT.toString()).put("documentVersion", 1).put("chunkId", CHUNK.toString())
                .put("locator", "样例:L1-L2");
        return body;
    }

    private static ObjectNode firstSession(ObjectNode page) {
        return (ObjectNode) page.at("/items/0");
    }

    private static ObjectNode firstSegment(ObjectNode message) {
        return (ObjectNode) message.at("/segments/0");
    }

    private static ObjectNode firstSource(ObjectNode message) {
        return (ObjectNode) message.at("/segments/0/source");
    }
}
