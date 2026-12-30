package com.industrialai.kb.knowledge.client;

import static com.industrialai.kb.knowledge.exception.KbFailure.Code.CAPACITY_LIMIT;
import static com.industrialai.kb.knowledge.exception.KbFailure.Code.UPSTREAM_ERROR;
import static com.industrialai.kb.knowledge.exception.KbFailure.Code.UPSTREAM_UNAVAILABLE;

import java.io.IOException;
import java.io.InputStream;
import java.net.SocketTimeoutException;
import java.nio.charset.StandardCharsets;
import java.util.UUID;

import com.fasterxml.jackson.databind.JsonNode;
import com.industrialai.kb.common.util.ProtocolJson;
import com.industrialai.kb.knowledge.enums.KbOperation;
import com.industrialai.kb.knowledge.exception.KbFailure;
import com.industrialai.kb.knowledge.model.req.KbRequest;
import org.apache.hc.core5.http.ClassicHttpResponse;
import org.apache.hc.core5.http.ContentType;
import org.apache.hc.core5.http.Header;
import org.apache.hc.core5.http.HttpHeaders;

/**
 * 校验 Python 响应头和有界 JSON，隔离上游的内部错误。
 *
 * <p>成功体还须通过对应操作和请求上下文的校验。失败只映射契约允许的错误码与等待时间，
 * 原始响应正文、上游错误消息以及任何其他响应头均不得出现在浏览器响应中。
 */
final class PythonResponseDecoder {

    private static final int MAX_RESPONSE_BYTES = 27 * 1024 * 1024;

    private PythonResponseDecoder() {
    }

    static Object decode(KbOperation operation, KbRequest input, UUID trace,
            ClassicHttpResponse response) throws IOException {
        Header[] echo = response.getHeaders(PythonClient.TRACE_HEADER);
        if (echo.length != 1 || !trace.toString().equals(echo[0].getValue()) || response.getEntity() == null) {
            throw new KbFailure(UPSTREAM_ERROR);
        }
        Header[] content = response.getHeaders(HttpHeaders.CONTENT_TYPE);
        if (content.length != 1) {
            throw new KbFailure(UPSTREAM_ERROR);
        }
        try {
            ContentType type = ContentType.parse(content[0].getValue());
            boolean problem = response.getCode() >= 400 && "application/problem+json".equalsIgnoreCase(type.getMimeType());
            if ((!"application/json".equalsIgnoreCase(type.getMimeType()) && !problem)
                    || (type.getCharset() != null && !StandardCharsets.UTF_8.equals(type.getCharset()))) {
                throw new KbFailure(UPSTREAM_ERROR);
            }
        } catch (IllegalArgumentException invalidType) {
            throw new KbFailure(UPSTREAM_ERROR);
        }
        try (InputStream stream = response.getEntity().getContent()) {
            JsonNode body = ProtocolJson.read(stream, MAX_RESPONSE_BYTES);
            if (response.getCode() == operation.successStatus) {
                return UpstreamData.verify(operation, input, body);
            }
            throw translate(response, body, trace);
        } catch (SocketTimeoutException timeout) {
            throw timeout;
        } catch (IOException invalidBody) {
            throw new KbFailure(UPSTREAM_ERROR);
        }
    }

    private static KbFailure translate(ClassicHttpResponse response, JsonNode body, UUID trace) {
        JsonNode code = body.path("code");
        JsonNode details = body.path("details");
        if (!code.isTextual() || !body.path("message").isTextual() || !body.path("retryable").isBoolean()
                || !details.isArray() || !details.isEmpty() || !trace.toString().equals(body.path("trace_id").textValue())) {
            return new KbFailure(UPSTREAM_ERROR);
        }
        int status = response.getCode();
        // Python 的 401 属于内部委派失败，不能让前端误清理已通过认证的浏览器身份。
        if (status == 503 || (status == 401 && code.textValue().equals("INTERNAL_AUTH_FAILED"))) {
            return new KbFailure(UPSTREAM_UNAVAILABLE);
        }
        KbFailure.Code mapped = KbFailure.Code.fromUpstream(status, code.textValue());
        if (mapped == CAPACITY_LIMIT) {
            Header[] after = response.getHeaders(HttpHeaders.RETRY_AFTER);
            if (after.length > 1 || (after.length == 1 && !after[0].getValue().matches("[0-9]{1,10}"))) {
                return new KbFailure(UPSTREAM_ERROR);
            }
            return new KbFailure(mapped, after.length == 1 ? after[0].getValue() : null);
        }
        return new KbFailure(mapped);
    }
}
