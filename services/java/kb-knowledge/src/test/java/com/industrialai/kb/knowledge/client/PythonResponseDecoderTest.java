package com.industrialai.kb.knowledge.client;

import static com.industrialai.kb.knowledge.enums.KbOperation.SAVE_SETTINGS;
import static com.industrialai.kb.knowledge.exception.KbFailure.Code.UPSTREAM_ERROR;
import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

import java.io.IOException;
import java.math.BigInteger;
import java.util.UUID;

import com.fasterxml.jackson.databind.node.JsonNodeFactory;
import com.industrialai.kb.knowledge.exception.KbFailure;
import com.industrialai.kb.knowledge.model.req.KbRequest;
import com.industrialai.kb.knowledge.model.resp.SettingsResp;
import org.apache.hc.core5.http.ContentType;
import org.apache.hc.core5.http.HttpHeaders;
import org.apache.hc.core5.http.io.entity.StringEntity;
import org.apache.hc.core5.http.message.BasicClassicHttpResponse;
import org.junit.jupiter.api.Test;

/**
 * 在真实 HTTP 解码器上校验上下文绑定和设置写回的比较交换协议。
 *
 * <p>使用内存响应，无需浏览器、凭据或 Python 服务。
 */
class PythonResponseDecoderTest {

    private static final UUID KB = UUID.randomUUID();
    private static final UUID TRACE = UUID.randomUUID();
    private static final BigInteger REVISION = BigInteger.valueOf(Long.MAX_VALUE);
    private static final BigInteger NEXT = REVISION.add(BigInteger.ONE);

    private final KbRequest request = new KbRequest(KB, null, null, 20, null,
            JsonNodeFactory.instance.objectNode().put("topK", 3).put("expectedRevision", REVISION));

    @Test
    void preservesLargeRevisionAndProjectsOnlyPublicFields() throws IOException {
        try (var response = reply(3, NEXT)) {
            assertThat(PythonResponseDecoder.decode(SAVE_SETTINGS, request, TRACE, response))
                    .isEqualTo(new SettingsResp(KB, 3, NEXT));
        }
    }

    @Test
    void rejectsWrongTopKOrRevisionEvenForSuccessfulStatus() throws IOException {
        try (var wrongValue = reply(4, NEXT);
                var stale = reply(3, REVISION);
                var jumped = reply(3, NEXT.add(BigInteger.ONE))) {
            assertInvalid(wrongValue);
            assertInvalid(stale);
            assertInvalid(jumped);
        }
    }

    @Test
    void rejectsDuplicateOrMismatchedTraceHeaders() throws IOException {
        try (var duplicate = reply(3, NEXT); var mismatch = reply(3, NEXT)) {
            duplicate.addHeader("X-Trace-Id", TRACE.toString());
            mismatch.setHeader("X-Trace-Id", UUID.randomUUID().toString());
            assertInvalid(duplicate);
            assertInvalid(mismatch);
        }
    }

    @Test
    void rejectsDuplicateJsonFieldsBeforeProjection() throws IOException {
        try (var response = reply(3, NEXT)) {
            String body = """
                    {"kbId":"%s","topK":2,"topK":3,"revision":%s}
                    """.formatted(KB, NEXT);
            response.setEntity(new StringEntity(body, ContentType.APPLICATION_JSON));
            assertInvalid(response);
        }
    }

    private void assertInvalid(BasicClassicHttpResponse response) {
        assertThatThrownBy(() -> PythonResponseDecoder.decode(SAVE_SETTINGS, request, TRACE, response))
                .isInstanceOfSatisfying(KbFailure.class, failure -> assertThat(failure.code).isEqualTo(UPSTREAM_ERROR));
    }

    private static BasicClassicHttpResponse reply(int topK, BigInteger revision) {
        var response = new BasicClassicHttpResponse(200);
        response.setHeader("X-Trace-Id", TRACE.toString());
        response.setHeader(HttpHeaders.CONTENT_TYPE, "application/json");
        String body = """
                {"kbId":"%s","topK":%d,"revision":%s,"internalField":"hidden"}
                """.formatted(KB, topK, revision);
        response.setEntity(new StringEntity(body, ContentType.APPLICATION_JSON));
        return response;
    }
}
