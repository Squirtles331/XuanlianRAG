package com.industrialai.kb.knowledge.client;

import static com.industrialai.kb.knowledge.enums.KbOperation.ASK_QUESTION;
import static com.industrialai.kb.knowledge.enums.KbOperation.LIST_MESSAGES;
import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertInstanceOf;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.io.IOException;
import java.math.BigInteger;
import java.nio.file.Path;
import java.util.List;
import java.util.UUID;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ObjectNode;
import com.industrialai.kb.knowledge.model.req.KbRequest;
import com.industrialai.kb.knowledge.model.resp.MessageResp;
import com.industrialai.kb.knowledge.model.resp.PageResp;
import org.junit.jupiter.api.Test;

/**
 * 检出 Java 按片段编号重排时造成的排名或来源错配。
 * <p>第一库三片按不同词项命中数得 2、3、1 分，两个入口均接收已排好的 2、1、3。
 * <p>仅从虚构语料构造输入，期望独立写定，不执行检索或授权检查。
 */
class SourceRankingOrderTest {

    private static final ObjectMapper JSON = new ObjectMapper();

    private static final Path CORPUS = Path.of("../../python/src/industrial_ai/kb_slice/sample_corpus.json");
    private static final String QUESTION = "冷却 过滤 外观 日期";
    private static final UUID KB = UUID.fromString("10000000-0000-4000-8000-000000000001");
    private static final UUID SESSION = UUID.fromString("40000000-0000-4000-8000-000000000001");
    private static final UUID DOCUMENT = UUID.fromString("20000000-0000-4000-8000-000000000001");

    @Test
    void askPreservesSourceRanking() throws IOException {
        var body = JSON.createObjectNode().put("question", QUESTION);
        var key = UUID.fromString("50000000-0000-4000-8000-000000000001");
        var request = new KbRequest(KB, SESSION, null, 20, key, body);

        Object result = UpstreamData.verify(ASK_QUESTION, request, rankedMessage());

        assertRanking(assertInstanceOf(MessageResp.class, result));
    }

    @Test
    void historyPreservesSourceRanking() throws IOException {
        var request = new KbRequest(KB, SESSION, null, 20, null, null);
        var page = JSON.createObjectNode().putNull("nextCursor");
        page.putArray("items").add(rankedMessage());

        Object result = UpstreamData.verify(LIST_MESSAGES, request, page);

        assertTrue(result instanceof PageResp<?>);
        var history = (PageResp<?>) result;
        assertNull(history.nextCursor());
        assertEquals(1, history.items().size());
        assertRanking(assertInstanceOf(MessageResp.class, history.items().get(0)));
    }

    private static ObjectNode rankedMessage() throws IOException {
        JsonNode corpus = JSON.readTree(CORPUS.toFile());
        JsonNode document = corpus.required("documents").required(0);
        assertEquals(KB.toString(), corpus.required("spaces").required(0).required("kbId").textValue());
        assertEquals(KB.toString(), document.required("kbId").textValue());
        JsonNode chunks = document.required("chunks");
        assertEquals(3, chunks.size());

        var message = JSON.createObjectNode()
                .put("messageId", "60000000-0000-4000-8000-000000000001")
                .put("sessionId", SESSION.toString()).put("kbId", KB.toString())
                .put("createdAt", "2026-12-26T05:00:00Z").put("question", QUESTION)
                .put("answerMode", "EXTRACTIVE").put("resultStatus", "ANSWERED")
                .put("appliedTopK", 3).put("settingsRevision", 1);
        var segments = message.putArray("segments");
        for (int number : List.of(2, 1, 3)) {
            JsonNode chunk = chunks.required(number - 1);
            int first = chunk.required("startLine").intValue();
            int last = chunk.required("endLine").intValue();
            assertEquals(first, last, "固定语料的每片仅含一行");
            var segment = segments.addObject();
            segment.set("text", document.required("lines").required(first - 1));
            var source = segment.putObject("source");
            source.set("documentId", document.required("documentId"));
            source.set("documentVersion", document.required("version"));
            source.set("chunkId", chunk.required("chunkId"));
            source.put("locator", document.required("title").textValue() + ":L" + first + "-L" + last);
        }
        return message;
    }

    private static void assertRanking(MessageResp message) {
        assertEquals(KB, message.kbId());
        assertEquals(SESSION, message.sessionId());
        assertEquals(QUESTION, message.question());
        assertEquals("ANSWERED", message.resultStatus());
        var segments = message.segments();
        assertEquals(3, segments.size());
        assertSegment(segments.get(0),
                "虚构样例：冷却检查第二项记录过滤器外观；发现异常时登记现象并交由有资质人员判断，不自动生成处置结论。",
                "30000000-0000-4000-8000-000000000002", "虚构冷却检查记录:L2-L2");
        assertSegment(segments.get(1),
                "虚构样例：冷却检查记录包括冷却液液位观察、日期与记录人；缺失字段标记待补，不视为检查完成。",
                "30000000-0000-4000-8000-000000000001", "虚构冷却检查记录:L1-L1");
        assertSegment(segments.get(2),
                "虚构样例：设备编号 DEMO-C01 的冷却检查第三项为对照上次记录；本样例不提供真实设备阈值。",
                "30000000-0000-4000-8000-000000000003", "虚构冷却检查记录:L3-L3");
    }

    private static void assertSegment(MessageResp.Segment segment, String text, String chunkId, String locator) {
        assertEquals(text, segment.text());
        var source = segment.source();
        assertEquals(DOCUMENT, source.documentId());
        assertEquals(BigInteger.ONE, source.documentVersion());
        assertEquals(UUID.fromString(chunkId), source.chunkId());
        assertEquals(locator, source.locator());
    }
}
