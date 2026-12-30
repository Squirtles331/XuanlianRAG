package com.industrialai.kb.knowledge.client;

import static com.industrialai.kb.knowledge.enums.KbOperation.ASK_QUESTION;
import static com.industrialai.kb.knowledge.enums.KbOperation.LIST_MESSAGES;
import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertInstanceOf;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.io.IOException;
import java.math.BigInteger;
import java.nio.file.Path;
import java.util.List;
import java.util.Map;
import java.util.UUID;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ObjectNode;
import com.industrialai.kb.knowledge.enums.KbOperation;
import com.industrialai.kb.knowledge.model.req.KbRequest;
import com.industrialai.kb.knowledge.model.resp.MessageResp;
import com.industrialai.kb.knowledge.model.resp.PageResp;
import org.junit.jupiter.api.Test;

/**
 * 防止问答和历史在重建来源时改写定位或打乱段序。
 * <p>前两库从只读语料取输入，按独立快照核对。合成目录仅覆盖 Java 消费端。
 * <p>不执行源端检索，也不验证实际授权或路径拒绝策略。
 */
class SourceLocatorCompatibilityTest {

    private static final ObjectMapper JSON = new ObjectMapper();

    private static final Path CORPUS = Path.of("../../python/src/industrial_ai/kb_slice/sample_corpus.json");
    private static final UUID SESSION = UUID.fromString("40000000-0000-4000-8000-000000000001");
    private static final UUID KEY = UUID.fromString("50000000-0000-4000-8000-000000000001");
    private static final String COOLING = "20000000-0000-4000-8000-000000000001";
    private static final String HANDOVER = "20000000-0000-4000-8000-000000000002";

    // “冷却检查”的三个二字词均命中前三片，同分时按 chunkId 升序。
    private static final List<MessageResp.Segment> COOLING_RANKS = List.of(
            sample("虚构样例：冷却检查记录包括冷却液液位观察、日期与记录人；缺失字段标记待补，不视为检查完成。",
                    COOLING, "30000000-0000-4000-8000-000000000001", "虚构冷却检查记录:L1-L1"),
            sample("虚构样例：冷却检查第二项记录过滤器外观；发现异常时登记现象并交由有资质人员判断，不自动生成处置结论。",
                    COOLING, "30000000-0000-4000-8000-000000000002", "虚构冷却检查记录:L2-L2"),
            sample("虚构样例：设备编号 DEMO-C01 的冷却检查第三项为对照上次记录；本样例不提供真实设备阈值。",
                    COOLING, "30000000-0000-4000-8000-000000000003", "虚构冷却检查记录:L3-L3"));
    private static final List<MessageResp.Segment> HANDOVER_RANKS = List.of(
            sample("虚构样例：项目星舟的交接记录需核对资料版本和缺项；此资料仅用于测试项目范围隔离。",
                    HANDOVER, "30000000-0000-4000-8000-000000000004", "虚构项目交接记录:L1-L1"));

    private static final UUID SYNTHETIC_KB = UUID.fromString("70000000-0000-4000-8000-000000000001");
    private static final String SYNTHETIC_DOCUMENT = "80000000-0000-4000-8000-000000000001";
    private static final Map<MessageResp.Source, String> SYNTHETIC_INDEX = Map.of(
            reference(1, "甲"), "合成摘录甲",
            reference(2, "乙".repeat(159) + "𠀀"), "合成摘录乙",
            reference(3, "第 3 行"), "合成摘录丙",
            reference(4, "样例/低压:L4-L4"), "合成摘录丁");

    @Test
    void askCooling() throws IOException {
        verifySample(ASK_QUESTION, 0, "10000000-0000-4000-8000-000000000001", "冷却检查", COOLING_RANKS);
    }

    @Test
    void listCooling() throws IOException {
        verifySample(LIST_MESSAGES, 0, "10000000-0000-4000-8000-000000000001", "冷却检查", COOLING_RANKS);
    }

    @Test
    void askHandover() throws IOException {
        verifySample(ASK_QUESTION, 1, "10000000-0000-4000-8000-000000000002", "项目星舟", HANDOVER_RANKS);
    }

    @Test
    void listHandover() throws IOException {
        verifySample(LIST_MESSAGES, 1, "10000000-0000-4000-8000-000000000002", "项目星舟", HANDOVER_RANKS);
    }

    @Test
    void askOneCodePoint() {
        verifySynthetic(ASK_QUESTION, 1, "甲", "合成摘录甲", 1);
    }

    @Test
    void listOneCodePoint() {
        verifySynthetic(LIST_MESSAGES, 1, "甲", "合成摘录甲", 1);
    }

    @Test
    void askSupplementaryAt160() {
        verifySynthetic(ASK_QUESTION, 2, upperBound(), "合成摘录乙", 160);
    }

    @Test
    void listSupplementaryAt160() {
        verifySynthetic(LIST_MESSAGES, 2, upperBound(), "合成摘录乙", 160);
    }

    @Test
    void askChineseLine() {
        verifySynthetic(ASK_QUESTION, 3, "第 3 行", "合成摘录丙", 5);
    }

    @Test
    void listChineseLine() {
        verifySynthetic(LIST_MESSAGES, 3, "第 3 行", "合成摘录丙", 5);
    }

    @Test
    void askRelativeTitle() {
        verifySynthetic(ASK_QUESTION, 4, "样例/低压:L4-L4", "合成摘录丁", 11);
    }

    @Test
    void listRelativeTitle() {
        verifySynthetic(LIST_MESSAGES, 4, "样例/低压:L4-L4", "合成摘录丁", 11);
    }

    private static MessageResp.Segment sample(String text, String document, String chunk, String locator) {
        return new MessageResp.Segment(text, new MessageResp.Source(
                UUID.fromString(document), BigInteger.ONE, UUID.fromString(chunk), locator));
    }

    private static void verifySample(KbOperation operation, int index, String kbId, String question,
            List<MessageResp.Segment> expected) throws IOException {
        JsonNode corpus = JSON.readTree(CORPUS.toFile());
        JsonNode document = corpus.required("documents").required(index);
        assertEquals(kbId, corpus.required("spaces").required(index).required("kbId").textValue());
        assertEquals(kbId, document.required("kbId").textValue());
        JsonNode chunks = document.required("chunks");
        assertEquals(expected.size(), chunks.size());
        var message = message(kbId, question);
        var segments = message.putArray("segments");
        for (JsonNode chunk : chunks) {
            int first = chunk.required("startLine").intValue();
            int last = chunk.required("endLine").intValue();
            assertEquals(first, last, "固定样例均为单行");
            var segment = segments.addObject();
            segment.set("text", document.required("lines").required(first - 1));
            var source = segment.putObject("source");
            source.set("documentId", document.required("documentId"));
            source.set("documentVersion", document.required("version"));
            source.set("chunkId", chunk.required("chunkId"));
            source.put("locator", document.required("title").textValue() + ":L" + first + "-L" + last);
        }

        var actual = verify(operation, UUID.fromString(kbId), question, message);
        assertEquals(expected.size(), actual.size());
        for (int rank = 0; rank < expected.size(); rank++) {
            var segment = actual.get(rank);
            var snapshot = expected.get(rank);
            assertEquals(snapshot.text(), segment.text());
            var source = segment.source();
            assertEquals(snapshot.source().documentId(), source.documentId());
            assertTrue(source.documentVersion().signum() > 0);
            assertEquals(snapshot.source().documentVersion(), source.documentVersion());
            assertEquals(snapshot.source().chunkId(), source.chunkId());
            assertEquals(snapshot.source().locator(), source.locator());
        }
    }

    private static MessageResp.Source reference(int line, String locator) {
        return new MessageResp.Source(UUID.fromString(SYNTHETIC_DOCUMENT), BigInteger.valueOf(7),
                UUID.fromString("90000000-0000-4000-8000-00000000000" + line), locator);
    }

    private static String upperBound() {
        String locator = "乙".repeat(159) + Character.toString(0x20000);
        assertEquals(161, locator.length());
        return locator;
    }

    private static void verifySynthetic(KbOperation operation, int line, String locator, String text, int points) {
        assertEquals(points, locator.codePointCount(0, locator.length()));
        var message = message(SYNTHETIC_KB.toString(), text);
        var segment = message.putArray("segments").addObject().put("text", text);
        segment.putObject("source").put("documentId", SYNTHETIC_DOCUMENT).put("documentVersion", 7)
                .put("chunkId", "90000000-0000-4000-8000-00000000000" + line).put("locator", locator);

        var result = verify(operation, SYNTHETIC_KB, text, message);
        assertEquals(1, result.size());
        var actual = result.get(0);
        assertEquals(locator, actual.source().locator());
        String indexed = SYNTHETIC_INDEX.get(actual.source());
        assertNotNull(indexed);
        assertEquals(text, indexed);
        assertEquals(indexed, actual.text());
    }

    private static ObjectNode message(String kbId, String question) {
        return JSON.createObjectNode()
                .put("messageId", "60000000-0000-4000-8000-000000000001")
                .put("sessionId", SESSION.toString()).put("kbId", kbId)
                .put("createdAt", "2026-12-26T05:00:00Z").put("question", question)
                .put("answerMode", "EXTRACTIVE").put("resultStatus", "ANSWERED")
                .put("appliedTopK", 5).put("settingsRevision", 1);
    }

    private static List<MessageResp.Segment> verify(KbOperation operation, UUID kbId,
            String question, ObjectNode message) {
        MessageResp result;
        if (operation == ASK_QUESTION) {
            var body = JSON.createObjectNode().put("question", question);
            var request = new KbRequest(kbId, SESSION, null, 20, KEY, body);
            result = assertInstanceOf(MessageResp.class, UpstreamData.verify(ASK_QUESTION, request, message));
        } else {
            assertEquals(LIST_MESSAGES, operation);
            var request = new KbRequest(kbId, SESSION, null, 20, null, null);
            var page = JSON.createObjectNode().putNull("nextCursor");
            page.putArray("items").add(message);
            Object verified = UpstreamData.verify(LIST_MESSAGES, request, page);
            assertTrue(verified instanceof PageResp<?>);
            var history = (PageResp<?>) verified;
            assertNull(history.nextCursor());
            assertEquals(1, history.items().size());
            result = assertInstanceOf(MessageResp.class, history.items().get(0));
        }
        assertEquals(kbId, result.kbId());
        assertEquals(SESSION, result.sessionId());
        assertEquals(question, result.question());
        assertEquals("ANSWERED", result.resultStatus());
        return result.segments();
    }
}
