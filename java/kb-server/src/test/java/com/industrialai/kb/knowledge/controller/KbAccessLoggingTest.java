package com.industrialai.kb.knowledge.controller;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.verifyNoMoreInteractions;
import static org.mockito.Mockito.when;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;

import java.io.IOException;
import java.math.BigInteger;
import java.nio.charset.StandardCharsets;
import java.nio.file.Path;
import java.time.Clock;
import java.time.Instant;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import java.util.concurrent.atomic.AtomicReference;

import ch.qos.logback.classic.Level;
import ch.qos.logback.classic.Logger;
import ch.qos.logback.classic.spi.ILoggingEvent;
import ch.qos.logback.core.read.ListAppender;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.industrialai.kb.common.security.DevAccess;
import com.industrialai.kb.knowledge.client.KbUpstreamErrors;
import com.industrialai.kb.knowledge.client.PythonClient;
import com.industrialai.kb.knowledge.enums.KbOperation;
import com.industrialai.kb.knowledge.exception.KbFailure;
import com.industrialai.kb.knowledge.model.req.KbRequest;
import com.industrialai.kb.knowledge.model.resp.MessageResp;
import com.industrialai.kb.knowledge.service.impl.DefaultKbService;
import com.industrialai.kb.knowledge.validation.KbRequestReader;
import com.industrialai.kb.support.RegistryFixture;
import jakarta.validation.Validation;
import org.apache.hc.core5.http.message.BasicClassicHttpResponse;
import org.junit.jupiter.api.io.TempDir;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.EnumSource;
import org.slf4j.LoggerFactory;
import org.springframework.http.MediaType;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;

/**
 * 检查正常请求与异常路径的实际日志事件。
 *
 * <p>使用真实私有登记和 MVC 入口，模拟上游成功、可预期失败及异常抛出。所有测试值为合成值。
 */
class KbAccessLoggingTest {

    private static final ObjectMapper JSON = new ObjectMapper();

    private static final String QUESTION = "合成日志问答原文";
    private static final String CURSOR = "synthetic-cursor-marker";
    private static final String PRIVATE_ERROR = "synthetic-upstream-exception";

    @TempDir
    Path temporary;

    @ParameterizedTest
    @EnumSource(Decision.class)
    void logsOnlyTheFixedDecisionFields(Decision decision) throws Exception {
        Path directory = RegistryFixture.privateDirectory(temporary, "registry");
        Path registry = directory.resolve("synthetic.json");
        UUID subject = UUID.randomUUID();
        String browser = token();
        String delegation = token();
        Instant now = Instant.now();
        JSON.writeValue(registry.toFile(), Map.of("users", List.of(
                user(subject, browser, delegation, now), user(UUID.randomUUID(), token(), token(), now))));
        UUID kb = UUID.randomUUID();
        UUID session = UUID.randomUUID();
        UUID incomingTrace = UUID.randomUUID();
        String path = "/api/v1/kb/knowledge-spaces/" + kb + "/sessions/" + session + "/messages";
        var upstream = mock(PythonClient.class);
        var trace = new AtomicReference<UUID>();
        when(upstream.execute(eq(decision.operation), any(), any(), any())).thenAnswer(call -> {
            KbRequest request = call.getArgument(1);
            DevAccess.Identity identity = call.getArgument(2);
            UUID outgoingTrace = call.getArgument(3);
            trace.set(outgoingTrace);
            assertThat(request.kbId()).isEqualTo(kb);
            assertThat(request.sessionId()).isEqualTo(session);
            assertThat(identity.subject()).isEqualTo(subject);
            assertThat(delegation.equals(identity.delegationToken())).isTrue();
            if (decision.operation == KbOperation.LIST_MESSAGES) {
                assertThat(request.cursor()).isEqualTo(CURSOR);
            } else {
                assertThat(request.body().path("question").textValue()).isEqualTo(QUESTION);
            }
            return reply(decision, kb, session, outgoingTrace);
        });

        var request = decision.operation == KbOperation.LIST_MESSAGES ? get(path).queryParam("cursor", CURSOR)
                : post(path).contentType(MediaType.APPLICATION_JSON).header("Idempotency-Key", UUID.randomUUID())
                        .content(JSON.createObjectNode().put("question", QUESTION).toString());
        request.header("Authorization", "Bearer " + browser).header("Host", "127.0.0.1:8080")
                .header("X-Trace-Id", incomingTrace).with(raw -> {
                    raw.setLocalPort(8080);
                    return raw;
                });

        Logger logger = (Logger) LoggerFactory.getLogger(KbAccessLog.class);
        var events = new ListAppender<ILoggingEvent>();
        events.start();
        logger.addAppender(events);
        try (var access = new DevAccess(directory, registry, Clock.systemUTC());
                var validators = Validation.buildDefaultValidatorFactory()) {
            var endpoint = new KbEndpoint(new DefaultKbService(access, upstream),
                    new KbRequestReader(5173, validators.getValidator()));
            var controller = new SessionController(endpoint);
            var mvc = MockMvcBuilders.standaloneSetup(controller).build();
            var response = mvc.perform(request).andReturn().getResponse();
            assertThat(response.getStatus()).isEqualTo(decision.status);
            assertThat(response.getHeader("Cache-Control")).isEqualTo("no-store");
            assertThat(response.getHeader("Retry-After")).isEqualTo(decision.retryAfter);
            String raw = response.getContentAsString(StandardCharsets.UTF_8);
            var envelope = JSON.readTree(raw);
            assertThat(envelope.properties()).extracting(Map.Entry::getKey)
                    .containsExactlyInAnyOrder("code", "message", "data", "traceId");
            assertThat(trace.get()).isNotNull().isNotEqualTo(incomingTrace);
            assertThat(envelope.path("traceId").textValue()).isEqualTo(trace.get().toString());
            assertThat(envelope.path("code").textValue()).isEqualTo(decision.code());
            if (decision.failure != null) {
                assertThat(envelope.path("data").isNull()).isTrue();
                assertThat(envelope.path("message").textValue()).isEqualTo(decision.failure.message);
                assertThat(raw).doesNotContain(QUESTION, CURSOR, PRIVATE_ERROR, browser, delegation,
                        subject.toString(), kb.toString(), session.toString(), incomingTrace.toString());
            }
            verify(upstream).execute(eq(decision.operation), any(), any(), eq(trace.get()));
            verifyNoMoreInteractions(upstream);
            assertThat(events.list).hasSize(1);
            var event = events.list.get(0);
            assertThat(event.getLevel()).isEqualTo(decision == Decision.UNEXPECTED ? Level.ERROR : Level.INFO);
            assertThat(event.getThrowableProxy()).isNull();
            assertThat(event.getFormattedMessage()).matches("service=kb-bff operation=" + decision.operation
                    + " decision=" + decision.code() + " traceId=" + trace.get() + " elapsedMs=[0-9]+");
        } finally {
            logger.detachAppender(events);
            events.stop();
        }
    }

    private static Object reply(Decision decision, UUID kb, UUID session, UUID trace) {
        return switch (decision) {
            case SUCCESS -> new MessageResp(UUID.randomUUID(), session, kb, "2026-12-26T00:00:00Z",
                    QUESTION, "EXTRACTIVE", "NO_RESULTS", 5, BigInteger.ONE, List.of());
            case EXPECTED -> throw problem(decision.operation, 404, "NOT_FOUND", null, trace);
            case CAPACITY -> throw problem(decision.operation, 429, "CAPACITY_LIMIT", "2", trace);
            case INVALID_WAIT -> throw problem(decision.operation, 429, "CAPACITY_LIMIT", PRIVATE_ERROR, trace);
            case UNEXPECTED -> throw new IllegalStateException(PRIVATE_ERROR + " " + QUESTION + " " + CURSOR);
        };
    }

    private static KbFailure problem(KbOperation operation, int status, String code, String retryAfter, UUID trace) {
        try (var response = new BasicClassicHttpResponse(status)) {
            if (retryAfter != null) {
                response.addHeader("Retry-After", retryAfter);
            }
            var body = JSON.createObjectNode().put("message", PRIVATE_ERROR)
                    .put("code", code).put("retryable", true).put("trace_id", trace.toString());
            body.putArray("details");
            return KbUpstreamErrors.translate(operation, response, body, trace);
        } catch (IOException failure) {
            throw new AssertionError(failure);
        }
    }

    private static Map<String, ?> user(UUID subject, String browser, String delegation, Instant now) {
        return Map.of("subject", subject, "browser", credential(browser, "kb-bff", now),
                "delegation", credential(delegation, "kb-python", now));
    }

    private static Map<String, ?> credential(String token, String audience, Instant now) {
        return Map.of("token", token, "audience", audience, "active", true, "purpose", "kb-local-development",
                "notBefore", now.minusSeconds(60).toString(), "expiresAt", now.plusSeconds(600).toString());
    }

    private static String token() {
        return UUID.randomUUID().toString().replace("-", "");
    }

    private enum Decision {
        SUCCESS(KbOperation.ASK_QUESTION, 201, null, null),
        EXPECTED(KbOperation.LIST_MESSAGES, 404, KbFailure.Code.NOT_FOUND, null),
        CAPACITY(KbOperation.ASK_QUESTION, 429, KbFailure.Code.CAPACITY_LIMIT, "2"),
        INVALID_WAIT(KbOperation.ASK_QUESTION, 502, KbFailure.Code.UPSTREAM_ERROR, null),
        UNEXPECTED(KbOperation.ASK_QUESTION, 500, KbFailure.Code.INTERNAL_ERROR, null);

        final KbOperation operation;
        final int status;
        final KbFailure.Code failure;
        final String retryAfter;

        Decision(KbOperation operation, int status, KbFailure.Code failure, String retryAfter) {
            this.operation = operation;
            this.status = status;
            this.failure = failure;
            this.retryAfter = retryAfter;
        }

        String code() {
            return failure == null ? "OK" : failure.name();
        }
    }
}
