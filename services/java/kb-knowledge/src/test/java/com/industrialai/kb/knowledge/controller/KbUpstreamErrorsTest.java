package com.industrialai.kb.knowledge.controller;

import static com.industrialai.kb.knowledge.exception.KbFailure.Code.UPSTREAM_ERROR;
import static com.industrialai.kb.knowledge.enums.KbOperation.ASK_QUESTION;
import static com.industrialai.kb.knowledge.enums.KbOperation.GET_SPACE;
import static org.assertj.core.api.Assertions.assertThat;

import java.io.IOException;
import java.util.UUID;
import java.util.stream.Stream;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ObjectNode;
import com.industrialai.kb.common.model.resp.Envelope;
import com.industrialai.kb.knowledge.client.KbUpstreamErrors;
import com.industrialai.kb.knowledge.exception.KbFailure;
import org.apache.hc.core5.http.HttpHeaders;
import org.apache.hc.core5.http.message.BasicClassicHttpResponse;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.Arguments;
import org.junit.jupiter.params.provider.CsvSource;
import org.junit.jupiter.params.provider.MethodSource;

class KbUpstreamErrorsTest {

    private static final ObjectMapper JSON = new ObjectMapper();

    private static final UUID TRACE = UUID.fromString("20000000-0000-4000-8000-000000000001");
    private static final String INTERNAL_TEXT = "合成内部错误正文";

    @ParameterizedTest(name = "{0} {1} becomes {2}")
    @CsvSource({
        "503, SERVICE_UNAVAILABLE, UPSTREAM_UNAVAILABLE",
        "504, UPSTREAM_TIMEOUT, UPSTREAM_TIMEOUT",
        "500, UNKNOWN_CODE, UPSTREAM_ERROR",
        "500, INTERNAL_ERROR, UPSTREAM_ERROR",
        "401, UNAUTHENTICATED, UPSTREAM_ERROR",
        "403, NOT_FOUND, UPSTREAM_ERROR",
        "403, FORBIDDEN, FORBIDDEN"
    })
    void mapsOnlyAllowedStatusAndCodeAndDropsNonCapacityWait(int status, String code, KbFailure.Code expected)
            throws IOException {
        try (var response = new BasicClassicHttpResponse(status)) {
            response.addHeader(HttpHeaders.RETRY_AFTER, "8");
            assertPublicError(KbUpstreamErrors.translate(GET_SPACE, response, problem(code), TRACE), expected);
        }
    }

    @ParameterizedTest(name = "{0}")
    @MethodSource("invalidProblems")
    void requiresEveryProblemFieldBeforeApplyingStatusSpecialCases(String scenario, ObjectNode body)
            throws IOException {
        try (var response = new BasicClassicHttpResponse(503)) {
            var failure = KbUpstreamErrors.translate(GET_SPACE, response, body, TRACE);
            assertThat(failure).as(scenario).satisfies(result -> assertPublicError(result, UPSTREAM_ERROR));
        }
    }

    @ParameterizedTest
    @CsvSource({"false, CAPACITY_LIMIT", "true, UPSTREAM_ERROR"})
    void allowsQuotaExhaustionWithoutWaitButRejectsConflictingWaits(boolean twoHeaders, KbFailure.Code expected)
            throws IOException {
        try (var response = new BasicClassicHttpResponse(429)) {
            if (twoHeaders) {
                response.addHeader(HttpHeaders.RETRY_AFTER, "1");
                response.addHeader(HttpHeaders.RETRY_AFTER, "2");
            }
            assertPublicError(KbUpstreamErrors.translate(ASK_QUESTION, response, problem("CAPACITY_LIMIT"), TRACE),
                    expected);
        }
    }

    private static Stream<Arguments> invalidProblems() {
        var valid = problem("UPSTREAM_UNAVAILABLE");
        var wrongDetails = valid.deepCopy();
        wrongDetails.putObject("details");
        return Stream.of(
                Arguments.of("problem: code is not text", valid.deepCopy().put("code", 503)),
                Arguments.of("problem: missing message", valid.deepCopy().without("message")),
                Arguments.of("problem: retryable is not boolean", valid.deepCopy().put("retryable", "false")),
                Arguments.of("problem: details is not an array", wrongDetails),
                Arguments.of("problem: trace belongs to another call",
                        valid.deepCopy().put("trace_id", "20000000-0000-4000-8000-000000000002")));
    }

    private static ObjectNode problem(String code) {
        var body = JSON.createObjectNode().put("code", code).put("message", INTERNAL_TEXT)
                .put("trace_id", TRACE.toString()).put("retryable", false);
        body.putArray("details");
        return body;
    }

    private static void assertPublicError(KbFailure failure, KbFailure.Code expected) {
        assertThat(failure.code).isEqualTo(expected);
        assertThat(failure.retryAfter).isNull();
        var response = KbResponses.failure(failure, TRACE);
        assertThat(response.getStatusCode().value()).isEqualTo(expected.status);
        assertThat(response.getHeaders().getCacheControl()).isEqualTo("no-store");
        assertThat(response.getHeaders()).doesNotContainKey(HttpHeaders.RETRY_AFTER);
        assertThat(response.getBody()).isEqualTo(new Envelope(expected.name(), expected.message, null, TRACE));
    }
}
